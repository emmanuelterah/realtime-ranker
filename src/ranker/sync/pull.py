"""Pull published artifacts from object storage into a server's artifact directories.

    python -m ranker.sync.pull --once     # init container: fetch what is published, then exit
    python -m ranker.sync.pull            # sidecar: check every RANKER_SYNC_INTERVAL_S

For each kind, a version is assembled in a hidden directory next to the others:
files whose checksum a local version already holds are copied from it, the rest
are downloaded, and every file is checked against the manifest. Only then is the
directory renamed into place and ``LATEST`` replaced, so the server's hot reload
never sees a partial version. The popularity file is replaced the same way.

A canary spec in the bucket is pulled last: the versions it pins are assembled first
(without moving ``LATEST``), then the spec is written, so the server never reads a spec
naming a version it lacks. A spec removed from the bucket is removed locally, which
stops the canary. Pinned versions are never pruned.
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
from ranker.common.canary import CanaryError, Experiments, read_spec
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


def _safe_name(name: object) -> bool:
    """Whether ``name`` is a single safe path component."""
    return (
        isinstance(name, str)
        and bool(name)
        and name not in (".", "..")
        and not any(ch in name for ch in ("/", "\\", ":", "\x00"))
    )


def _local_blobs(root: Path) -> dict[str, Path]:
    """sha256 -> a file holding it, from the manifests of the versions under ``root``."""
    found: dict[str, Path] = {}
    for manifest in root.glob(f"*/{MANIFEST}"):
        if manifest.parent.name.startswith(".") or not _safe_name(manifest.parent.name):
            continue
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        files = data.get("files")
        if not isinstance(files, dict):
            continue
        for name, sha in files.items():
            if not _safe_name(name) or not isinstance(sha, str):
                continue
            path = manifest.parent / name
            if path.is_file():
                found.setdefault(sha, path)
    return found


def _fetch(bucket: Bucket, sha: str, dest: Path, local: dict[str, Path]) -> tuple[int, int]:
    """Put the blob ``sha`` at ``dest``, from a local copy if there is one; returns
    (downloaded bytes, reused bytes). A corrupt local copy falls back to the bucket; a
    corrupt bucket blob raises ``ChecksumError``."""
    source = local.get(sha)
    if source is not None:
        try:
            shutil.copyfile(source, dest)
            if sha256_file(dest) == sha:
                return 0, dest.stat().st_size
        except OSError:
            pass
        dest.unlink(missing_ok=True)
    bucket.download(sha, dest)
    if sha256_file(dest) != sha:
        raise ChecksumError(f"{dest.name} does not match its manifest")
    return dest.stat().st_size, 0


def _verified_version(root: Path, version: str, manifest: dict[str, object]) -> bool:
    """Whether ``root/version`` holds exactly the files and manifest ``manifest`` names."""
    if not _safe_name(version):
        return False
    directory = root / version
    manifest_path = directory / MANIFEST
    if not manifest_path.is_file():
        return False
    try:
        local = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(local, dict) or local != manifest:
        return False
    files = manifest.get("files")
    if not isinstance(files, dict):
        return False
    for name, sha in files.items():
        if not _safe_name(name) or not isinstance(sha, str):
            return False
        path = directory / name
        if not path.is_file() or sha256_file(path) != sha:
            return False
    return True


def _remote_version(bucket: Bucket, kind: str) -> tuple[str, dict[str, object]] | None:
    """The published version of ``kind`` and its manifest; ``None`` if none is published."""
    pointer = bucket.get(bucket.latest_key(kind))
    if pointer is None:
        return None
    version = pointer.decode("utf-8").strip()
    if not _safe_name(version):
        raise ValueError(f"{kind}/LATEST names an unsafe version: {version!r}")
    body = bucket.get(bucket.manifest_key(kind, version))
    if body is None:
        raise FileNotFoundError(f"{kind}/LATEST names {version}, which has no manifest")
    manifest = json.loads(body)
    if not isinstance(manifest, dict):
        raise ValueError(f"{kind}/{version} manifest is not an object")
    return version, manifest


def pull_root(
    bucket: Bucket, kind: str, root: Path, keep: int, protect: frozenset[str] = frozenset()
) -> Pulled:
    """Bring ``root`` to the published version of ``kind`` and keep ``keep`` versions, and
    any in ``protect``."""
    remote = _remote_version(bucket, kind)
    if remote is None:
        return Pulled(kind, "absent")
    version, manifest = remote
    pointer = root / LATEST
    current = pointer.read_text(encoding="utf-8").strip() if pointer.exists() else None
    if current == version and _verified_version(root, version, manifest):
        return Pulled(kind, "unchanged", version)
    downloaded, reused = _assemble(bucket, root, version, manifest)
    _write_atomic(pointer, (version + "\n").encode("utf-8"))
    prune(root, version, keep, protect)
    return Pulled(kind, "updated", version, downloaded, reused)


def _assemble(
    bucket: Bucket, root: Path, version: str, manifest: dict[str, object]
) -> tuple[int, int]:
    """Put ``version`` under ``root``, checked against ``manifest``, unless it is already
    there and verified; returns (downloaded bytes, reused bytes)."""
    if not _safe_name(version):
        raise ValueError(f"unsafe artifact version: {version!r}")
    if _verified_version(root, version, manifest):
        return 0, 0
    root.mkdir(parents=True, exist_ok=True)
    partial = root / f"{PARTIAL}{version}"
    shutil.rmtree(partial, ignore_errors=True)
    partial.mkdir()
    local = _local_blobs(root)
    downloaded = reused = 0
    try:
        files = manifest.get("files")
        if not isinstance(files, dict):
            raise ValueError(f"{version} manifest has no files mapping")
        for name, sha in sorted(files.items()):
            if not _safe_name(name) or not isinstance(sha, str):
                raise ValueError(f"{version} manifest has an unsafe file entry: {name!r}")
            got, kept = _fetch(bucket, sha, partial / name, local)
            downloaded, reused = downloaded + got, reused + kept
        (partial / MANIFEST).write_text(
            json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8"
        )
    except Exception:
        shutil.rmtree(partial, ignore_errors=True)
        raise
    shutil.rmtree(root / version, ignore_errors=True)
    os.replace(partial, root / version)
    return downloaded, reused


def prune(root: Path, current: str, keep: int, protect: frozenset[str] = frozenset()) -> list[str]:
    """Delete all but the ``keep`` most recently pulled versions (``current`` and those in
    ``protect`` always stay) and any leftover partial directories; returns the deleted
    names."""
    kept = {current, *protect}
    versions = [
        d for d in root.iterdir() if d.is_dir() and (d / MANIFEST).exists() and d.name not in kept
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


def pull_canary(bucket: Bucket, paths: dict[str, Path], spec_path: Path) -> Pulled:
    """Bring the local canary spec, and the versions it pins, to the bucket's."""
    raw = bucket.get(bucket.canary_key())
    if raw is None:
        if spec_path.exists():
            spec_path.unlink()
            return Pulled("canary", "updated", None)
        return Pulled("canary", "absent")
    spec = Experiments.from_json(json.loads(raw))
    names = ",".join(e.name for e in spec.items)
    downloaded = reused = 0
    pins = {(k, v) for e in spec.items for k, v in e.versions.items()}
    for kind, version in sorted(pins):
        body = bucket.get(bucket.manifest_key(kind, version))
        if body is None:
            raise FileNotFoundError(f"the canary pins {kind} {version}, which has no manifest")
        got, kept = _assemble(bucket, paths[kind], version, json.loads(body))
        downloaded, reused = downloaded + got, reused + kept
    if spec_path.exists() and spec_path.read_bytes() == raw:
        result = "updated" if downloaded or reused else "unchanged"
        return Pulled("canary", result, names, downloaded, reused)
    spec_path.parent.mkdir(parents=True, exist_ok=True)
    _write_atomic(spec_path, raw)
    return Pulled("canary", "updated", names, downloaded, reused)


def pinned(spec_path: Path) -> dict[str, frozenset[str]]:
    """Versions the local spec's experiments pin, per kind; empty without a valid spec."""
    try:
        spec = read_spec(spec_path)
    except CanaryError:
        return {}
    if spec is None:
        return {}
    out: dict[str, set[str]] = {}
    for experiment in spec.items:
        for kind, version in experiment.versions.items():
            out.setdefault(kind, set()).add(version)
    return {kind: frozenset(found) for kind, found in out.items()}


def pull_all(
    bucket: Bucket, paths: dict[str, Path], keep: int, spec_path: Path | None = None
) -> list[Pulled]:
    """Pull every kind in ``KINDS`` order, then the canary spec if ``spec_path`` is given; a
    kind that fails is reported as ``failed`` and the others still run."""
    protect = pinned(spec_path) if spec_path is not None else {}
    results = []
    for kind in (*KINDS, "canary") if spec_path is not None else KINDS:
        try:
            if kind == "popularity":
                pulled = pull_popularity(bucket, paths[kind])
            elif kind == "canary":
                assert spec_path is not None
                pulled = pull_canary(bucket, paths, spec_path)
            else:
                pulled = pull_root(bucket, kind, paths[kind], keep, protect.get(kind, frozenset()))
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
        results = pull_all(bucket, paths, sync.keep_versions, cfg.canary_path)
        sys.exit(1 if any(r.result == "failed" for r in results) else 0)
    if sync.metrics_port:
        start_http_server(sync.metrics_port)
    while True:
        pull_all(bucket, paths, sync.keep_versions, cfg.canary_path)
        time.sleep(sync.interval_s)


if __name__ == "__main__":
    main()
