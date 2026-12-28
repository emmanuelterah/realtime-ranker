"""Canary experiments: the spec file and the assignment of users to arms.

A spec lists experiments. Each names the share of users who get its candidate, the
artifact versions it pins in place of ``LATEST``, the serving parameters it sets, and
the layer it belongs to (by default its own name):

    {"experiments": [
        {"name": "ranker-7", "share": 0.1, "layer": "ranking",
         "versions": {"ranker": "ranker-7"}},
        {"name": "ranker-8", "share": 0.1, "layer": "ranking",
         "versions": {"ranker": "ranker-8"}},
        {"name": "diverse", "share": 0.2, "params": {"category_decay": 0.7}}
    ]}

A user's position in a layer is SHA-256 of the layer name and the user id, so every
replica and the offline analysis agree without shared state. Experiments in one layer
take consecutive ranges of it, so a user is in at most one of them; the users in none
of them are that layer's control. Layers hash independently, so their experiments
overlap at random. Experiments in different layers may not change the same thing: the
same parameter, or artifacts of the same family (a ranker is bound to its retriever).
The older single-experiment form, ``{"name": ..., "share": ..., "versions": ...}``, is
read as one experiment in its own layer.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import math
import os
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

CONTROL = "control"
CANDIDATE = "candidate"
PINNABLE = ("retrieval", "als", "ranker", "ranker_als")
FAMILY = {"retrieval": "two_tower", "ranker": "two_tower", "als": "als", "ranker_als": "als"}
# Serving parameters an experiment may set, with their valid ranges.
PARAMS: dict[str, tuple[float, float]] = {
    "category_decay": (1e-9, 1.0),
    "retrieval_candidates": (1, 1_000),
}
# Pipelines a spec may need, its control included.
MAX_VARIANTS = 16
_NAME = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


class CanaryError(ValueError):
    """A canary spec is malformed."""


def bucket_of(salt: str, user_id: str) -> float:
    """The user's position in [0, 1) for ``salt``, from SHA-256 of both."""
    digest = hashlib.sha256(f"{salt}:{user_id}".encode()).digest()
    return int.from_bytes(digest[:8], "big") / 2**64


def arm_of(experiment: str, share: float, user_id: str) -> str:
    """``candidate`` for users whose bucket is below ``share``, else ``control``: the arm in
    an experiment alone in a layer named after it."""
    return CANDIDATE if bucket_of(experiment, user_id) < share else CONTROL


def _check_name(kind: str, value: str) -> None:
    """Raise unless ``value`` is 1-64 of [A-Za-z0-9._-]."""
    if not _NAME.match(value):
        raise CanaryError(f"{kind} {value!r} must be 1-64 of [A-Za-z0-9._-]")


@dataclass(frozen=True)
class CanarySpec:
    """One experiment: its name, share, pinned versions, parameters and layer."""

    name: str
    share: float
    versions: Mapping[str, str] = field(default_factory=dict)
    params: Mapping[str, float] = field(default_factory=dict)
    layer: str = ""

    def __post_init__(self) -> None:
        """Default the layer to the name, and reject a bad name, a share outside (0, 1),
        nothing to change, or unknown or out-of-range pins and parameters."""
        if not self.layer:
            object.__setattr__(self, "layer", self.name)
        _check_name("experiment name", self.name)
        _check_name("layer", self.layer)
        if not 0 < self.share < 1:
            raise CanaryError(f"share {self.share} must be between 0 and 1")
        if not self.versions and not self.params:
            raise CanaryError("an experiment must pin a version or set a parameter")
        unknown = sorted(set(self.versions) - set(PINNABLE))
        if unknown:
            raise CanaryError(f"cannot pin {', '.join(unknown)}; pinnable: {PINNABLE}")
        for kind, version in self.versions.items():
            _check_name(f"{kind} version", version)
        families = {FAMILY[kind] for kind in self.versions}
        if len(families) > 1:
            raise CanaryError(
                "an experiment cannot pin both candidate sources "
                f"({', '.join(sorted(families))}); pin one retriever and its ranker"
            )
        for name, value in self.params.items():
            if name not in PARAMS:
                raise CanaryError(f"cannot set {name}; settable: {sorted(PARAMS)}")
            low, high = PARAMS[name]
            if not low <= value <= high:
                raise CanaryError(f"{name} {value} must be in [{low:g}, {high:g}]")

    @classmethod
    def from_json(cls, data: object) -> CanarySpec:
        """Parse one decoded experiment."""
        if not isinstance(data, dict):
            raise CanaryError("an experiment must be a JSON object")
        versions = data.get("versions", {})
        params = data.get("params", {})
        if not isinstance(versions, dict) or not isinstance(params, dict):
            raise CanaryError("versions and params must be objects")
        try:
            return cls(
                str(data["name"]),
                float(data["share"]),
                {str(k): str(v) for k, v in versions.items()},
                {str(k): float(v) for k, v in params.items()},
                str(data.get("layer") or ""),
            )
        except (KeyError, TypeError, ValueError) as exc:
            if isinstance(exc, CanaryError):
                raise
            raise CanaryError(f"an experiment needs a name and a numeric share: {exc}") from exc

    def to_json(self) -> dict[str, Any]:
        """The experiment as a JSON-ready dict."""
        out: dict[str, Any] = {"name": self.name, "share": self.share, "layer": self.layer}
        if self.versions:
            out["versions"] = dict(self.versions)
        if self.params:
            out["params"] = dict(self.params)
        return out

    def changes(self) -> set[str]:
        """What the experiment changes: version families and parameter names."""
        return {f"family:{FAMILY[k]}" for k in self.versions} | {f"param:{p}" for p in self.params}


@dataclass(frozen=True)
class Experiments:
    """The experiments of a spec, in layers."""

    items: tuple[CanarySpec, ...]

    def __post_init__(self) -> None:
        """Reject duplicate names, a layer whose shares leave no control, two layers that
        change the same thing, and more than ``MAX_VARIANTS`` pipelines."""
        if not self.items:
            raise CanaryError("a spec needs at least one experiment")
        names = [e.name for e in self.items]
        if len(set(names)) != len(names):
            raise CanaryError("experiment names must be unique")
        owner: dict[str, str] = {}
        layers = self.layers()
        for layer, members in layers.items():
            if sum(e.share for e in members) >= 1:
                raise CanaryError(f"layer {layer!r} leaves no control users")
            for change in set().union(*(e.changes() for e in members)):
                if owner.setdefault(change, layer) != layer:
                    raise CanaryError(
                        f"layers {owner[change]!r} and {layer!r} both change "
                        f"{change.split(':', 1)[1]}; put those experiments in one layer"
                    )
        for (first, first_members), (second, second_members) in itertools.combinations(
            layers.items(), 2
        ):
            first_families = {FAMILY[k] for e in first_members for k in e.versions}
            second_families = {FAMILY[k] for e in second_members for k in e.versions}
            if any(a != b for a in first_families for b in second_families):
                raise CanaryError(
                    f"layers {first!r} and {second!r} pin different candidate sources; "
                    "put those experiments in one layer"
                )
        variants = math.prod(len(m) + 1 for m in layers.values())
        if variants > MAX_VARIANTS:
            raise CanaryError(f"{variants} pipelines needed; at most {MAX_VARIANTS}")

    def layers(self) -> dict[str, list[CanarySpec]]:
        """Experiments by layer, in spec order."""
        out: dict[str, list[CanarySpec]] = {}
        for experiment in self.items:
            out.setdefault(experiment.layer, []).append(experiment)
        return out

    def get(self, name: str) -> CanarySpec | None:
        """The experiment called ``name``, if any."""
        return next((e for e in self.items if e.name == name), None)

    def control_share(self, name: str) -> float:
        """The share of users who are control for experiment ``name``: its layer's rest."""
        experiment = self.get(name)
        if experiment is None:
            raise CanaryError(f"no experiment {name!r}")
        return 1 - sum(e.share for e in self.layers()[experiment.layer])

    def assign(self, user_id: str) -> dict[str, str]:
        """The user's arm in each experiment of a layer where it is candidate or control;
        an experiment whose layer put the user in another experiment is left out."""
        arms: dict[str, str] = {}
        for layer, members in self.layers().items():
            position, start = bucket_of(layer, user_id), 0.0
            chosen = None
            for experiment in members:
                if start <= position < start + experiment.share:
                    chosen = experiment
                    break
                start += experiment.share
            if chosen is not None:
                arms[chosen.name] = CANDIDATE
            else:
                arms.update({e.name: CONTROL for e in members})
        return arms

    def variants(self) -> Iterator[tuple[str, ...]]:
        """Every combination of candidate experiments, at most one per layer; the empty
        one is control."""
        options = [[None, *members] for members in self.layers().values()]
        for combo in itertools.product(*options):
            yield tuple(e.name for e in combo if e is not None)

    def overrides(self, variant: tuple[str, ...]) -> tuple[dict[str, str], dict[str, float]]:
        """The pinned versions and parameters of the experiments in ``variant``."""
        pins: dict[str, str] = {}
        params: dict[str, float] = {}
        for name in variant:
            experiment = self.get(name)
            assert experiment is not None
            pins.update(experiment.versions)
            params.update(experiment.params)
        return pins, params

    @classmethod
    def from_json(cls, data: object) -> Experiments:
        """Parse a decoded spec, in either form."""
        if isinstance(data, dict) and "experiments" in data:
            items = data["experiments"]
            if not isinstance(items, list):
                raise CanaryError("experiments must be a list")
            return cls(tuple(CanarySpec.from_json(item) for item in items))
        return cls((CanarySpec.from_json(data),))

    def to_json(self) -> dict[str, Any]:
        """The spec as a JSON-ready dict."""
        return {"experiments": [e.to_json() for e in self.items]}

    def without(self, name: str) -> Experiments | None:
        """The spec without experiment ``name``; ``None`` if none would remain."""
        rest = tuple(e for e in self.items if e.name != name)
        return Experiments(rest) if rest else None

    def with_experiment(self, experiment: CanarySpec) -> Experiments:
        """The spec with ``experiment`` added, replacing one of the same name."""
        rest = tuple(e for e in self.items if e.name != experiment.name)
        return Experiments((*rest, experiment))


def read_spec(path: Path) -> Experiments | None:
    """The spec at ``path``; ``None`` if there is no file. Raises ``CanaryError`` if it is
    malformed."""
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise CanaryError(f"{path} is not JSON: {exc}") from exc
    return Experiments.from_json(data)


def write_spec(path: Path, spec: Experiments) -> None:
    """Write ``spec`` to ``path`` in one rename."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(spec.to_json(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)
