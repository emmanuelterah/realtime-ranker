"""Compact the event files shipped to the bucket into one Parquet file.

    python -m ranker.offline.compact --from logs/events/ --to logs/compacted/

Each run downloads the previous compacted file and the event files modified since its
watermark, writes their distinct events, oldest first, as one zstd Parquet file under
``--to``, then replaces the manifest (``ranker.sync.compacted``). The new watermark is
the start of the run's listing minus ``--margin-s``, so a file still being uploaded
when the listing ran is picked up next time. Compacted files older than the previous
one are deleted after the manifest is replaced, so a reader that just read the old
manifest still finds its file.
"""

from __future__ import annotations

import argparse
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb

from ranker.sync.bucket import Bucket, SyncSettings
from ranker.sync.compacted import Compacted, latest, manifest_key
from ranker.sync.ship import pull

COLUMNS = "event_id, event_type, user_id, item_id, ts, surface, locale, device"


def write_compacted(sources: list[str], out: Path) -> int:
    """Write the distinct events of the Parquet files ``sources`` (paths or globs) to
    ``out``, oldest first; the number of events."""
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    listed = ", ".join(f"'{s}'" for s in sources)
    con.execute(
        f"""
        COPY (
            SELECT DISTINCT ON (event_id) {COLUMNS}
            FROM read_parquet([{listed}], union_by_name = true)
            ORDER BY ts, event_id
        ) TO '{out}' (FORMAT parquet, COMPRESSION zstd)
        """
    )
    count = con.execute(f"SELECT count(*) FROM read_parquet('{out}')").fetchall()[0][0]
    return int(count)


def compact(
    bucket: Bucket,
    source: str,
    target: str,
    scratch: Path,
    *,
    margin_s: int = 300,
    now: datetime | None = None,
) -> Compacted | None:
    """Compact ``source`` into ``target``; the new manifest, or ``None`` if there is
    nothing to compact."""
    start = now or datetime.now(UTC)
    scratch.mkdir(parents=True, exist_ok=True)
    previous = latest(bucket, target)
    sources: list[str] = []
    if previous is not None:
        old = scratch / "previous.parquet"
        bucket.download_from(previous.key, old)
        sources.append(str(old))
    files = pull(bucket, source, scratch / "events", None if previous is None else previous.since())
    if files:
        sources.append(str(scratch / "events" / "**" / "*.parquet"))
    if not sources:
        return None
    out = scratch / "compacted.parquet"
    events = write_compacted(sources, out)
    watermark = (start - timedelta(seconds=margin_s)).isoformat()
    key = f"{bucket.prefix}{target}events-{start.strftime('%Y%m%dT%H%M%SZ')}.parquet"
    bucket.upload_to(out, key)
    manifest = Compacted(
        key, watermark, margin_s, events, files + (previous.files if previous else 0)
    )
    bucket.put(manifest_key(bucket, target), manifest.to_json())
    keep = {key, manifest_key(bucket, target)} | ({previous.key} if previous else set())
    for stale in bucket.listing(target):
        if stale not in keep:
            bucket.delete(stale)
    return manifest


def main() -> None:
    """CLI: run one compaction and print its manifest."""
    parser = argparse.ArgumentParser(description="Compact shipped event files")
    parser.add_argument("--from", dest="source", default="logs/events/")
    parser.add_argument("--to", dest="target", default="logs/compacted/")
    parser.add_argument("--margin-s", type=int, default=300)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="compact-") as scratch:
        manifest = compact(
            Bucket.from_settings(SyncSettings()),
            args.source,
            args.target,
            Path(scratch),
            margin_s=args.margin_s,
        )
    print("nothing to compact" if manifest is None else manifest.to_json().decode())


if __name__ == "__main__":
    main()
