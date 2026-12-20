"""Canary experiments: the spec file and the assignment of users to arms.

A spec names the experiment, the share of users who get the candidate, and the artifact
versions the candidate pins in place of ``LATEST``:

    {"name": "ranker-7", "share": 0.1, "versions": {"ranker": "ranker-7"}}

A user's arm depends only on the experiment name and the user id, so every replica, and
the offline analysis, assigns a user the same way without sharing state, and a new
experiment reshuffles users.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

CONTROL = "control"
CANDIDATE = "candidate"
PINNABLE = ("retrieval", "als", "ranker", "ranker_als")
_NAME = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


class CanaryError(ValueError):
    """A canary spec is malformed."""


def bucket_of(experiment: str, user_id: str) -> float:
    """The user's position in [0, 1) for ``experiment``, from SHA-256 of both."""
    digest = hashlib.sha256(f"{experiment}:{user_id}".encode()).digest()
    return int.from_bytes(digest[:8], "big") / 2**64


def arm_of(experiment: str, share: float, user_id: str) -> str:
    """``candidate`` for users whose bucket is below ``share``, else ``control``."""
    return CANDIDATE if bucket_of(experiment, user_id) < share else CONTROL


@dataclass(frozen=True)
class CanarySpec:
    """An experiment: its name, the candidate's share of users and its pinned versions."""

    name: str
    share: float
    versions: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Reject a bad name, a share outside (0, 1), or no or unknown pinned versions."""
        if not _NAME.match(self.name):
            raise CanaryError(f"experiment name {self.name!r} must be 1-64 of [A-Za-z0-9._-]")
        if not 0 < self.share < 1:
            raise CanaryError(f"share {self.share} must be between 0 and 1")
        if not self.versions:
            raise CanaryError("a canary must pin at least one version")
        unknown = sorted(set(self.versions) - set(PINNABLE))
        if unknown:
            raise CanaryError(f"cannot pin {', '.join(unknown)}; pinnable: {PINNABLE}")
        for kind, version in self.versions.items():
            if not _NAME.match(version):
                raise CanaryError(f"{kind} version {version!r} is not a version name")

    @classmethod
    def from_json(cls, data: object) -> CanarySpec:
        """Parse a decoded spec."""
        if not isinstance(data, dict):
            raise CanaryError("a canary spec must be a JSON object")
        versions = data.get("versions")
        if not isinstance(versions, dict):
            raise CanaryError("versions must be an object of kind -> version")
        try:
            share = float(data["share"])
            name = str(data["name"])
        except (KeyError, TypeError, ValueError) as exc:
            raise CanaryError(f"a canary spec needs a name and a numeric share: {exc}") from exc
        return cls(name, share, {str(k): str(v) for k, v in versions.items()})

    def to_json(self) -> dict[str, Any]:
        """The spec as a JSON-ready dict."""
        return {"name": self.name, "share": self.share, "versions": dict(self.versions)}

    def arm(self, user_id: str) -> str:
        """The arm ``user_id`` is in."""
        return arm_of(self.name, self.share, user_id)


def read_spec(path: Path) -> CanarySpec | None:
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
    return CanarySpec.from_json(data)


def write_spec(path: Path, spec: CanarySpec) -> None:
    """Write ``spec`` to ``path`` in one rename."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(spec.to_json(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)
