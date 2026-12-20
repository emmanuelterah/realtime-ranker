"""Start, stop, promote and show experiments, in object storage or on local disk.

    python -m ranker.sync.canary start ranker-7 --share 0.1 --pin ranker=ranker-7
    python -m ranker.sync.canary start diverse --share 0.2 --param category_decay=0.7
    python -m ranker.sync.canary start ranker-8 --share 0.1 --layer ranking --pin ...
    python -m ranker.sync.canary status
    python -m ranker.sync.canary promote ranker-7
    python -m ranker.sync.canary stop diverse     # or with no name: stop every experiment

Against the bucket in ``RANKER_SYNC_*`` by default; every replica's puller then mirrors
the spec. With ``--local`` the spec and pointers are written under the local artifact
roots (``RANKER_*``), for a single server or a shared volume. Pinned versions must
already be there: publish them with ``python -m ranker.sync.publish ... --stage``.
``start`` adds an experiment to the spec, or replaces one of the same name; the spec as a
whole must stay valid (see ``ranker.common.canary``). ``promote`` points each kind the
experiment pins at its version and then removes the experiment, so its candidate users
never fall back to the old models in between. An experiment that sets parameters cannot
be promoted this way: parameters are deployment settings.
"""

from __future__ import annotations

import argparse
import json
import os
from collections.abc import Sequence
from typing import Protocol

from ranker.common.artifacts import LATEST, MANIFEST
from ranker.common.canary import CanaryError, CanarySpec, Experiments, read_spec, write_spec
from ranker.common.config import Settings
from ranker.sync.bucket import Bucket, SyncSettings, local_paths


class Target(Protocol):
    """Where a canary spec and the artifact pointers live."""

    def has_version(self, kind: str, version: str) -> bool:
        """True if ``kind``'s ``version`` is present."""

    def read(self) -> Experiments | None:
        """The current spec, if any."""

    def write(self, spec: Experiments) -> None:
        """Make ``spec`` the current spec."""

    def remove(self) -> None:
        """Remove the current spec."""

    def point(self, kind: str, version: str) -> None:
        """Point ``kind``'s ``LATEST`` at ``version``."""


class LocalTarget:
    """The local artifact roots and ``canary_path``."""

    def __init__(self, cfg: Settings) -> None:
        """Use the paths in ``cfg``."""
        self._paths = local_paths(cfg)
        self._spec = cfg.canary_path

    def has_version(self, kind: str, version: str) -> bool:
        """True if ``<root>/<version>/manifest.json`` exists."""
        return (self._paths[kind] / version / MANIFEST).exists()

    def read(self) -> Experiments | None:
        """The spec file, if any."""
        return read_spec(self._spec)

    def write(self, spec: Experiments) -> None:
        """Write the spec file in one rename."""
        write_spec(self._spec, spec)

    def remove(self) -> None:
        """Delete the spec file, if any."""
        self._spec.unlink(missing_ok=True)

    def point(self, kind: str, version: str) -> None:
        """Rewrite ``<root>/LATEST`` in one rename."""
        pointer = self._paths[kind] / LATEST
        tmp = pointer.with_name(f".{LATEST}.tmp")
        tmp.write_text(version + "\n", encoding="utf-8")
        os.replace(tmp, pointer)


class BucketTarget:
    """The bucket's ``canary.json`` and ``LATEST`` pointers."""

    def __init__(self, bucket: Bucket) -> None:
        """Use ``bucket``."""
        self._bucket = bucket

    def has_version(self, kind: str, version: str) -> bool:
        """True if the version's manifest is published."""
        return self._bucket.exists(self._bucket.manifest_key(kind, version))

    def read(self) -> Experiments | None:
        """The bucket's spec, if any."""
        raw = self._bucket.get(self._bucket.canary_key())
        return None if raw is None else Experiments.from_json(json.loads(raw))

    def write(self, spec: Experiments) -> None:
        """Upload the spec."""
        body = json.dumps(spec.to_json(), indent=2, sort_keys=True) + "\n"
        self._bucket.put(self._bucket.canary_key(), body.encode("utf-8"))

    def remove(self) -> None:
        """Delete the spec."""
        self._bucket.delete(self._bucket.canary_key())

    def point(self, kind: str, version: str) -> None:
        """Rewrite ``kind``'s ``LATEST`` in the bucket."""
        self._bucket.put(self._bucket.latest_key(kind), (version + "\n").encode("utf-8"))


def start(target: Target, experiment: CanarySpec) -> Experiments:
    """Add ``experiment`` (or replace one of its name) once every version it pins is
    present; the new spec."""
    absent = [f"{k} {v}" for k, v in experiment.versions.items() if not target.has_version(k, v)]
    if absent:
        raise CanaryError(f"not published: {', '.join(absent)}")
    current = target.read()
    spec = current.with_experiment(experiment) if current else Experiments((experiment,))
    target.write(spec)
    return spec


def _running(target: Target, name: str | None) -> tuple[Experiments, CanarySpec]:
    """The spec and the experiment ``name``, which may be left out if it is the only one."""
    spec = target.read()
    if spec is None:
        raise CanaryError("no experiment is running")
    if name is None:
        if len(spec.items) > 1:
            raise CanaryError("several experiments are running; name one")
        return spec, spec.items[0]
    experiment = spec.get(name)
    if experiment is None:
        raise CanaryError(f"no experiment {name!r} is running")
    return spec, experiment


def stop(target: Target, name: str | None = None) -> None:
    """End experiment ``name``, or every experiment if ``None``."""
    spec = target.read()
    if name is None or spec is None:
        target.remove()
        return
    _write_rest(target, spec, name)


def promote(target: Target, name: str | None = None) -> CanarySpec:
    """Point each kind experiment ``name`` pins at its version, then end the experiment."""
    spec, experiment = _running(target, name)
    if experiment.params:
        settings = ", ".join(f"RANKER_{k.upper()}={v:g}" for k, v in experiment.params.items())
        raise CanaryError(
            f"{experiment.name} sets parameters; set {settings} in the deployment, then stop it"
        )
    for kind, version in experiment.versions.items():
        target.point(kind, version)
    _write_rest(target, spec, experiment.name)
    return experiment


def _write_rest(target: Target, spec: Experiments, name: str) -> None:
    """Write ``spec`` without experiment ``name``, or remove it if none would remain."""
    rest = spec.without(name)
    if rest is None:
        target.remove()
    else:
        target.write(rest)


def _param(value: str) -> tuple[str, float]:
    """Parse ``NAME=VALUE``."""
    name, _, number = value.partition("=")
    try:
        return name, float(number)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"expected NAME=NUMBER, got {value!r}") from exc


def _pin(value: str) -> tuple[str, str]:
    """Parse ``KIND=VERSION``."""
    kind, _, version = value.partition("=")
    if not kind or not version:
        raise argparse.ArgumentTypeError(f"expected KIND=VERSION, got {value!r}")
    return kind, version


def main(argv: Sequence[str] | None = None) -> None:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--local", action="store_true", help="use the local artifact roots")
    sub = parser.add_subparsers(dest="command", required=True)
    begin = sub.add_parser("start", help="add or replace an experiment")
    begin.add_argument("name")
    begin.add_argument("--share", type=float, required=True)
    begin.add_argument("--pin", type=_pin, action="append", default=[])
    begin.add_argument("--param", type=_param, action="append", default=[])
    begin.add_argument("--layer", default="", help="default: the experiment's own name")
    for name in ("stop", "promote"):
        sub.add_parser(name).add_argument("name", nargs="?")
    sub.add_parser("status")
    args = parser.parse_args(argv)
    target: Target = (
        LocalTarget(Settings())
        if args.local
        else BucketTarget(Bucket.from_settings(SyncSettings()))
    )
    if args.command == "start":
        experiment = CanarySpec(args.name, args.share, dict(args.pin), dict(args.param), args.layer)
        spec = start(target, experiment)
        print(f"{experiment.name} started; {len(spec.items)} experiment(s) running")
    elif args.command == "stop":
        stop(target, args.name)
        print(f"{args.name or 'every experiment'} stopped")
    elif args.command == "promote":
        experiment = promote(target, args.name)
        print(f"{experiment.name} promoted: {dict(experiment.versions)} now serve everyone")
    else:
        current = target.read()
        print(json.dumps(current.to_json() if current else None, indent=2))


if __name__ == "__main__":
    main()
