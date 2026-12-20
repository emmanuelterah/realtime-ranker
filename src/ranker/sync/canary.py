"""Start, stop, promote and show a canary, in object storage or on local disk.

    python -m ranker.sync.canary start ranker-7 --share 0.1 --pin ranker=ranker-7
    python -m ranker.sync.canary status
    python -m ranker.sync.canary promote
    python -m ranker.sync.canary stop

Against the bucket in ``RANKER_SYNC_*`` by default; every replica's puller then mirrors
the spec. With ``--local`` the spec and pointers are written under the local artifact
roots (``RANKER_*``), for a single server or a shared volume. Pinned versions must
already be there: publish them with ``python -m ranker.sync.publish ... --stage``.
``promote`` points each pinned kind's ``LATEST`` at its version and then removes the
spec, so candidate users never fall back to the old models in between.
"""

from __future__ import annotations

import argparse
import json
import os
from collections.abc import Sequence
from typing import Protocol

from ranker.common.artifacts import LATEST, MANIFEST
from ranker.common.canary import CanaryError, CanarySpec, read_spec, write_spec
from ranker.common.config import Settings
from ranker.sync.bucket import Bucket, SyncSettings, local_paths


class Target(Protocol):
    """Where a canary spec and the artifact pointers live."""

    def has_version(self, kind: str, version: str) -> bool:
        """True if ``kind``'s ``version`` is present."""

    def read(self) -> CanarySpec | None:
        """The current spec, if any."""

    def write(self, spec: CanarySpec) -> None:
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

    def read(self) -> CanarySpec | None:
        """The spec file, if any."""
        return read_spec(self._spec)

    def write(self, spec: CanarySpec) -> None:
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

    def read(self) -> CanarySpec | None:
        """The bucket's spec, if any."""
        raw = self._bucket.get(self._bucket.canary_key())
        return None if raw is None else CanarySpec.from_json(json.loads(raw))

    def write(self, spec: CanarySpec) -> None:
        """Upload the spec."""
        body = json.dumps(spec.to_json(), indent=2, sort_keys=True) + "\n"
        self._bucket.put(self._bucket.canary_key(), body.encode("utf-8"))

    def remove(self) -> None:
        """Delete the spec."""
        self._bucket.delete(self._bucket.canary_key())

    def point(self, kind: str, version: str) -> None:
        """Rewrite ``kind``'s ``LATEST`` in the bucket."""
        self._bucket.put(self._bucket.latest_key(kind), (version + "\n").encode("utf-8"))


def start(target: Target, spec: CanarySpec) -> None:
    """Start (or replace) the canary once every pinned version is present."""
    absent = [f"{k} {v}" for k, v in spec.versions.items() if not target.has_version(k, v)]
    if absent:
        raise CanaryError(f"not published: {', '.join(absent)}")
    target.write(spec)


def promote(target: Target) -> CanarySpec:
    """Point each pinned kind at its candidate version, then end the canary."""
    spec = target.read()
    if spec is None:
        raise CanaryError("no canary is running")
    for kind, version in spec.versions.items():
        target.point(kind, version)
    target.remove()
    return spec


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
    begin = sub.add_parser("start", help="start or replace the canary")
    begin.add_argument("name")
    begin.add_argument("--share", type=float, required=True)
    begin.add_argument("--pin", type=_pin, action="append", required=True)
    for name in ("stop", "promote", "status"):
        sub.add_parser(name)
    args = parser.parse_args(argv)
    target: Target = (
        LocalTarget(Settings())
        if args.local
        else BucketTarget(Bucket.from_settings(SyncSettings()))
    )
    if args.command == "start":
        spec = CanarySpec(args.name, args.share, dict(args.pin))
        start(target, spec)
        print(f"canary {spec.name} started: {spec.share:.0%} of users on {dict(spec.versions)}")
    elif args.command == "stop":
        target.remove()
        print("canary stopped")
    elif args.command == "promote":
        spec = promote(target)
        print(f"canary {spec.name} promoted: {dict(spec.versions)} now serve everyone")
    else:
        current = target.read()
        print(json.dumps(current.to_json() if current else None, indent=2))


if __name__ == "__main__":
    main()
