"""Publish a built artifact to object storage.

    python -m ranker.sync.publish ranker artifacts/ranker
    python -m ranker.sync.publish popularity artifacts/popularity.json
    python -m ranker.sync.publish ranker artifacts/ranker --version ranker-7 --stage

An artifact root publishes the version its ``LATEST`` names (or ``--version``).
``--stage`` uploads it without moving the bucket's ``LATEST``, so a canary can pin it.
Every file is checked against its manifest first; blobs already in the bucket are
not uploaded again.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ranker.common.artifacts import LATEST, MANIFEST
from ranker.common.hashing import sha256_file
from ranker.sync.bucket import KINDS, POPULARITY_FILE, Bucket, SyncSettings


class ChecksumError(ValueError):
    """A file does not match the checksum its manifest gives."""


@dataclass(frozen=True)
class Published:
    """What one publish wrote."""

    kind: str
    version: str
    files: int
    uploaded: int
    uploaded_bytes: int
    skipped_bytes: int


def publish_files(
    bucket: Bucket,
    kind: str,
    manifest: dict[str, Any],
    paths: dict[str, Path],
    point_latest: bool = True,
) -> Published:
    """Upload the blobs of ``paths`` (name -> local file) that the bucket lacks, then the
    manifest, then, if ``point_latest``, point ``kind``'s ``LATEST`` at its version."""
    version = str(manifest["version"])
    uploaded = uploaded_bytes = skipped_bytes = 0
    for name, sha in sorted(manifest["files"].items()):
        path = paths[name]
        if sha256_file(path) != sha:
            raise ChecksumError(f"{path} does not match its manifest")
        size = path.stat().st_size
        if bucket.exists(bucket.blob_key(sha)):
            skipped_bytes += size
            continue
        bucket.upload(path, sha)
        uploaded += 1
        uploaded_bytes += size
    body = json.dumps(manifest, indent=2, sort_keys=True).encode("utf-8")
    bucket.put(bucket.manifest_key(kind, version), body)
    if point_latest:
        bucket.put(bucket.latest_key(kind), (version + "\n").encode("utf-8"))
    return Published(kind, version, len(paths), uploaded, uploaded_bytes, skipped_bytes)


def publish_version(
    bucket: Bucket,
    kind: str,
    root: Path,
    version: str | None = None,
    point_latest: bool = True,
) -> Published:
    """Publish ``root/<version>``, by default the version ``root/LATEST`` names, moving the
    bucket's ``LATEST`` to it only if ``point_latest``."""
    if version is None:
        version = (root / LATEST).read_text(encoding="utf-8").strip()
    directory = root / version
    manifest = json.loads((directory / MANIFEST).read_text(encoding="utf-8"))
    paths = {name: directory / name for name in manifest["files"]}
    return publish_files(bucket, kind, manifest, paths, point_latest)


def popularity_manifest(path: Path) -> dict[str, Any]:
    """A manifest for the single popularity file, versioned by its content."""
    sha = sha256_file(path)
    return {"version": f"popularity-{sha[:16]}", "files": {POPULARITY_FILE: sha}}


def publish_popularity(bucket: Bucket, path: Path) -> Published:
    """Publish the popularity file at ``path``."""
    return publish_files(bucket, "popularity", popularity_manifest(path), {POPULARITY_FILE: path})


def main(argv: list[str] | None = None) -> None:
    """CLI: publish one artifact and print what was uploaded."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("kind", choices=KINDS)
    parser.add_argument("path", type=Path, help="artifact root, or the popularity file")
    parser.add_argument("--version", default=None, help="version under the root (default: LATEST)")
    parser.add_argument(
        "--stage", action="store_true", help="upload without moving LATEST, for a canary"
    )
    args = parser.parse_args(argv)
    bucket = Bucket.from_settings(SyncSettings())
    if args.kind == "popularity":
        result = publish_popularity(bucket, args.path)
    else:
        result = publish_version(bucket, args.kind, args.path, args.version, not args.stage)
    print(
        f"{result.kind} {result.version}: {result.uploaded} of {result.files} files uploaded "
        f"({result.uploaded_bytes:,} bytes), {result.skipped_bytes:,} bytes already stored"
    )


if __name__ == "__main__":
    main()
