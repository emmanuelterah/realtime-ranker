"""Ship finished files to object storage, and fetch them back for a job.

    python -m ranker.sync.ship push --dir /var/log/ranker --to logs/serve/ --delete --gzip
    python -m ranker.sync.ship push --dir /srv/events --to logs/events/ --pattern '*.parquet'
    python -m ranker.sync.ship pull --from logs/serve/ --dir /work/serve --max-age-days 30

``push`` uploads every finished file under ``--dir`` (files whose names start with a dot
or end in ``.part`` are still being written) that is not yet in the bucket, keyed by its
path relative to ``--dir``; with ``--gzip`` it uploads each file gzipped, its key ending
in ``.gz``. With ``--delete`` it removes each file once it is in the bucket. Without
``--once`` it repeats every ``RANKER_SYNC_INTERVAL_S`` seconds and, on SIGTERM, makes a
last pass before exiting. ``pull`` downloads every object under the
prefix that is missing locally or differs in size.
"""

from __future__ import annotations

import argparse
import gzip
import os
import shutil
import signal
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from prometheus_client import start_http_server

from ranker.common.config import Settings
from ranker.common.logging import configure_logging, get_logger
from ranker.common.metrics import SHIP_FILES, SHIP_PENDING, SHIP_SUCCESS
from ranker.sync.bucket import Bucket, SyncSettings


@dataclass
class Shipped:
    """The outcome of one push pass."""

    uploaded: int = 0
    failed: int = 0
    deleted: int = 0


def finished(directory: Path, pattern: str) -> list[Path]:
    """Files under ``directory`` matching ``pattern`` that are no longer being written,
    sorted by path."""
    return sorted(
        path
        for path in directory.rglob(pattern)
        if path.is_file() and not path.name.startswith(".") and not path.name.endswith(".part")
    )


class Shipper:
    """Uploads the finished files of one directory under one bucket prefix."""

    def __init__(
        self,
        bucket: Bucket,
        directory: Path,
        to: str,
        pattern: str,
        *,
        delete: bool,
        compress: bool = False,
        scratch: Path | None = None,
    ) -> None:
        """Ship ``directory``'s files matching ``pattern`` to ``to`` under the bucket
        prefix, gzipped into ``scratch`` (default: the temp directory) if ``compress``,
        deleting them after upload if ``delete``."""
        self._bucket = bucket
        self._compress = compress
        self._scratch = scratch or Path(tempfile.gettempdir())
        self._dir = directory
        self._to = to
        self._pattern = pattern
        self._delete = delete
        self.stream = to.strip("/").replace("/", "_") or "root"

    def key(self, path: Path) -> str:
        """The bucket key of the local file ``path``."""
        suffix = ".gz" if self._compress else ""
        return f"{self._bucket.prefix}{self._to}{path.relative_to(self._dir).as_posix()}{suffix}"

    def _upload(self, path: Path, key: str) -> None:
        """Upload ``path`` at ``key``, gzipped first if compressing."""
        if not self._compress:
            self._bucket.upload_to(path, key)
            return
        packed = self._scratch / f".{path.name}.gz"
        try:
            with (
                path.open("rb") as source,
                packed.open("wb") as raw,
                gzip.GzipFile(fileobj=raw, mode="wb", compresslevel=6, mtime=0) as target,
            ):
                shutil.copyfileobj(source, target)
            self._bucket.upload_to(packed, key)
        finally:
            packed.unlink(missing_ok=True)

    def push(self) -> Shipped:
        """Upload every finished file not yet shipped; a failed upload is retried on the
        next pass. The bucket listing is refreshed each pass so a file removed from the
        bucket is uploaded again before it is deleted locally."""
        shipped = set(self._bucket.listing(self._to))
        result = Shipped()
        for path in finished(self._dir, self._pattern):
            key = self.key(path)
            if key not in shipped:
                try:
                    self._upload(path, key)
                except Exception:  # pylint: disable=broad-exception-caught
                    result.failed += 1
                    get_logger().exception("ship failed", extra={"fields": {"key": key}})
                    continue
                shipped.add(key)
                result.uploaded += 1
            if self._delete:
                path.unlink()
                result.deleted += 1
        return result

    def record(self, result: Shipped) -> None:
        """Count ``result`` in the metrics."""
        SHIP_FILES.labels(self.stream, "uploaded").inc(result.uploaded)
        SHIP_FILES.labels(self.stream, "failed").inc(result.failed)
        SHIP_PENDING.labels(self.stream).set(result.failed)
        if not result.failed:
            SHIP_SUCCESS.labels(self.stream).set(time.time())


def _relative_key(key: str, base: str) -> Path | None:
    """The safe relative path of ``key`` under ``base``, or ``None`` if it would escape."""
    if not key.startswith(base):
        return None
    relative = key[len(base) :]
    if not relative or relative.startswith("/") or "\\" in relative:
        return None
    parts = relative.split("/")
    if any(not part or part in (".", "..") or ":" in part or "\x00" in part for part in parts):
        return None
    return Path(*parts)


def pull(bucket: Bucket, source: str, directory: Path, since: datetime | None = None) -> int:
    """Download each object under ``source`` modified at or after ``since`` that is
    missing from ``directory`` or differs in size; the number downloaded. Keys that would
    escape ``directory`` are skipped."""
    downloaded = 0
    base = f"{bucket.prefix}{source}"
    root = directory.resolve()
    for key, (size, modified) in sorted(bucket.listing(source).items()):
        if since is not None and modified < since:
            continue
        relative = _relative_key(key, base)
        if relative is None:
            get_logger().warning(
                "skipping unsafe object key", extra={"fields": {"key": key}}
            )
            continue
        dest = (directory / relative).resolve()
        if root not in dest.parents:
            get_logger().warning(
                "skipping object key outside destination", extra={"fields": {"key": key}}
            )
            continue
        if dest.is_file() and dest.stat().st_size == size:
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(f".{dest.name}.tmp")
        bucket.download_from(key, tmp)
        os.replace(tmp, dest)
        downloaded += 1
    return downloaded


def run_push(shipper: Shipper, interval_s: float, stop: threading.Event) -> None:
    """Push every ``interval_s`` seconds until ``stop`` is set, then push once more."""
    while True:
        stopping = stop.wait(interval_s)
        try:
            shipper.record(shipper.push())
        except Exception:  # pylint: disable=broad-exception-caught
            get_logger().exception("ship pass failed", extra={"fields": {"stream": shipper.stream}})
        if stopping:
            return


def main(argv: list[str] | None = None) -> None:
    """CLI: push (exits 1 on ``--once`` if an upload failed) or pull."""
    parser = argparse.ArgumentParser(prog="python -m ranker.sync.ship")
    sub = parser.add_subparsers(dest="mode", required=True)
    push_args = sub.add_parser("push", help="upload finished files")
    push_args.add_argument("--dir", type=Path, required=True)
    push_args.add_argument("--to", required=True, help="key prefix under the bucket prefix")
    push_args.add_argument("--pattern", default="*.jsonl")
    push_args.add_argument("--delete", action="store_true", help="delete files once shipped")
    push_args.add_argument("--gzip", action="store_true", help="upload files gzipped")
    push_args.add_argument("--once", action="store_true")
    push_args.add_argument("--metrics-port", type=int, default=0)
    pull_args = sub.add_parser("pull", help="download objects under a prefix")
    pull_args.add_argument("--from", dest="source", required=True)
    pull_args.add_argument("--dir", type=Path, required=True)
    pull_args.add_argument("--max-age-days", type=float, default=None)
    args = parser.parse_args(argv)
    cfg, sync = Settings(), SyncSettings()
    configure_logging(cfg.log_level)
    bucket = Bucket.from_settings(sync)
    if args.mode == "pull":
        since = None
        if args.max_age_days is not None:
            since = datetime.now(UTC) - timedelta(days=args.max_age_days)
        count = pull(bucket, args.source, args.dir, since)
        print(f"pulled {count} files from {args.source}")
        return
    shipper = Shipper(
        bucket, args.dir, args.to, args.pattern, delete=args.delete, compress=args.gzip
    )
    if args.once:
        result = shipper.push()
        print(f"shipped {result.uploaded}, failed {result.failed}, deleted {result.deleted}")
        sys.exit(1 if result.failed else 0)
    if args.metrics_port:
        start_http_server(args.metrics_port)
    stop = threading.Event()

    def on_term(signum: int, frame: Any) -> None:
        """Ask the loop to make its last pass."""
        del signum, frame
        stop.set()

    signal.signal(signal.SIGTERM, on_term)
    run_push(shipper, sync.interval_s, stop)


if __name__ == "__main__":
    main()
