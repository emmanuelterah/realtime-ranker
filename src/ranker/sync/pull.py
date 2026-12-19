"""Pull published artifacts from object storage into a server's artifact directories.

    python -m ranker.sync.pull --once     # init container: fetch what is published, then exit
    python -m ranker.sync.pull            # sidecar: check every RANKER_SYNC_INTERVAL_S

For each kind, a version is assembled in a hidden directory next to the others:
files whose checksum a local version already holds are copied from it, the rest
are downloaded, and every file is checked against the manifest. Only then is the
directory renamed into place and ``LATEST`` replaced, so the server's hot reload
never sees a partial version. The popularity file is replaced the same way.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from prometheus_client import start_http_server

from ranker.common.artifacts import LATEST, MANIFEST
from ranker.common.config import Settings
from ranker.common.hashing import sha256_file
from ranker.common.logging import configure_logging, get_logger
from ranker.common.metrics import SYNC_BYTES, SYNC_RUNS, SYNC_SUCCESS
from ranker.sync.bucket import KINDS, POPULARITY_FILE, Bucket, SyncSettings, local_paths
from ranker.sync.publish import ChecksumError

PARTIAL = ".partial-"


@dataclass(frozen=True)
class Pulled:
    """The outcome of pulling one kind."""

    kind: str
    result: str
    version: str | None = None
    downloaded_bytes: int = 0
    reused_bytes: int = 0


def _write_atomic(path: Path, data: bytes) -> None:
    """Replace ``path`` with ``data`` in one rename."""
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _local_blobs(root: Path) -> dict[str, Path]:
    """sha256 -> a file holding it, from the manifests of the versions under ``root``."""
    found: dict[str, Path] = {}
    for manifest in root.glob(f"*/{MANIFEST}"):
        if manifest.parent.name.startswith("."):
            continue
        files = json.loads(manifest.read_text(encoding="utf-8")).get("files", {})
        for name, sha in files.items():
            if (manifest.parent / name).is_file():
                found.setdefault(sha, manifest.parent / name)
    return found


def _fetch(bucket: Bucket, sha: str, dest: Path, local: dict[str, Path]) -> tuple[int, int]:
    """Put the blob ``sha`` at ``dest``, from a local copy if there is one; returns
    (downloaded bytes, reused bytes). Raises ``ChecksumError`` on a mismatch."""
    source = local.get(sha)
    if source is not None:
        shutil.copyfile(source, dest)
    else:
        bucket.download(sha, dest)
    if sha256_file(dest) != sha:
        raise ChecksumError(f"{dest.name} does not match its manifest")
    size = dest.stat().st_size
    return (0, size) if source is not None else (size, 0)


def _remote_version(bucket: Bucket, kind: str) -> tuple[str, dict[str, object]] | None:
    """The published version of ``kind`` and its manifest; ``None`` if none is published."""
    pointer = bucket.get(bucket.latest_key(kind))
    if pointer is None:
        return None
    version = pointer.decode("utf-8").strip()
    body = bucket.get(bucket.manifest_key(kind, version))
    if body is None:
        raise FileNotFoundError(f"{kind}/LATEST names {version}, which has no manifest")
    return version, json.loads(body)


def pull_root(bucket: Bucket, kind: str, root: Path, keep: int) -> Pulled:
    """Bring ``root`` to the published version of ``kind`` and keep ``keep`` versions."""
    remote = _remote_version(bucket, kind)
    if remote is None:
        return Pulled(kind, "absent")
    version, manifest = remote
    pointer = root / LATEST
    current = pointer.read_text(encoding="utf-8").strip() if pointer.exists() else None
    if current == version and (root / version / MANIFEST).exists():
        return Pulled(kind, "unchanged", version)
    root.mkdir(parents=True, exist_ok=True)
    partial = root / f"{PARTIAL}{version}"
    shutil.rmtree(partial, ignore_errors=True)
    partial.mkdir()
    local = _local_blobs(root)
    downloaded = reused = 0
    try:
        files = manifest["files"]
        assert isinstance(files, dict)
        for name, sha in sorted(files.items()):
            got, kept = _fetch(bucket, str(sha), partial / name, local)
            downloaded, reused = downloaded + got, reused + kept
        (partial / MANIFEST).write_text(
            json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8"
        )
    except Exception:
        shutil.rmtree(partial, ignore_errors=True)
        raise
    shutil.rmtree(root / version, ignore_errors=True)
    os.replace(partial, root / version)
    _write_atomic(pointer, (version + "\n").encode("utf-8"))
    prune(root, version, keep)
    return Pulled(kind, "updated", version, downloaded, reused)


def prune(root: Path, current: str, keep: int) -> list[str]:
    """Delete all but the ``keep`` most recently pulled versions (``current`` always stays)
    and any leftover partial directories; returns the deleted names."""
    versions = [
        d for d in root.iterdir() if d.is_dir() and (d / MANIFEST).exists() and d.name != current
    ]
    versions.sort(key=lambda d: d.stat().st_mtime, reverse=True)
    doomed = versions[max(0, keep - 1) :]
    doomed += [d for d in root.iterdir() if d.is_dir() and d.name.startswith(PARTIAL)]
    for directory in doomed:
        shutil.rmtree(directory, ignore_errors=True)
    return sorted(d.name for d in doomed)


def pull_popularity(bucket: Bucket, path: Path) -> Pulled:
    """Bring the popularity file at ``path`` to the published one."""
    remote = _remote_version(bucket, "popularity")
    if remote is None:
        return Pulled("popularity", "absent")
    version, manifest = remote
    files = manifest["files"]
    assert isinstance(files, dict)
    sha = str(files[POPULARITY_FILE])
    if path.exists() and sha256_file(path) == sha:
        return Pulled("popularity", "unchanged", version)
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f".{path.name}.partial")
    try:
        downloaded, _ = _fetch(bucket, sha, partial, {})
    except Exception:
        partial.unlink(missing_ok=True)
        raise
    os.replace(partial, path)
    return Pulled("popularity", "updated", version, downloaded, 0)


def pull_all(bucket: Bucket, paths: dict[str, Path], keep: int) -> list[Pulled]:
    """Pull every kind in ``KINDS`` order; a kind that fails is reported as ``failed`` and
    the others still run."""
    results = []
    for kind in KINDS:
        try:
            if kind == "popularity":
                pulled = pull_popularity(bucket, paths[kind])
            else:
                pulled = pull_root(bucket, kind, paths[kind], keep)
        except Exception:  # pylint: disable=broad-exception-caught
            get_logger().exception("artifact pull failed", extra={"fields": {"kind": kind}})
            pulled = Pulled(kind, "failed")
        record(pulled)
        results.append(pulled)
    return results


def record(pulled: Pulled) -> None:
    """Count ``pulled`` in the metrics and log an update."""
    SYNC_RUNS.labels(pulled.kind, pulled.result).inc()
    if pulled.result == "failed":
        return
    SYNC_SUCCESS.labels(pulled.kind).set(time.time())
    SYNC_BYTES.labels(pulled.kind, "downloaded").inc(pulled.downloaded_bytes)
    SYNC_BYTES.labels(pulled.kind, "reused").inc(pulled.reused_bytes)
    if pulled.result == "updated":
        get_logger().info(
            "artifact pulled",
            extra={
                "fields": {
                    "kind": pulled.kind,
                    "version": pulled.version,
                    "downloaded_bytes": pulled.downloaded_bytes,
                    "reused_bytes": pulled.reused_bytes,
                }
            },
        )


def main(argv: list[str] | None = None) -> None:
    """CLI: pull once (exit 1 if a kind failed) or forever."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--once", action="store_true", help="pull once and exit")
    args = parser.parse_args(argv)
    cfg, sync = Settings(), SyncSettings()
    configure_logging(cfg.log_level)
    bucket = Bucket.from_settings(sync)
    paths = local_paths(cfg)
    if args.once:
        results = pull_all(bucket, paths, sync.keep_versions)
        sys.exit(1 if any(r.result == "failed" for r in results) else 0)
    if sync.metrics_port:
        start_http_server(sync.metrics_port)
    while True:
        pull_all(bucket, paths, sync.keep_versions)
        time.sleep(sync.interval_s)


if __name__ == "__main__":
    main()
