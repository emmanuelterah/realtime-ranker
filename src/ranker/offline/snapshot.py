"""Immutable, content-addressed snapshots of the offline store.

Training never reads "the latest data". It reads a snapshot, identified by the
SHA-256 of its contents (DESIGN.md §9.2). A snapshot is:

    <root>/snapshots/<hash16>/events.parquet   deduplicated, sorted by (ts, event_id)
    <root>/snapshots/<hash16>/manifest.json    hash, row counts, time range, versions

The bytes are deterministic for a given input and library versions (both are
recorded in the manifest), so the same store produces the same hash.

    python -m ranker.offline.snapshot --root data/offline
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from ranker.offline.store import EVENT_SCHEMA, PARQUET_OPTIONS, OfflineStore

LATEST = "LATEST"
SNAPSHOT_ROW_GROUP = 1_000_000


@dataclass(frozen=True)
class Manifest:
    """Everything recorded about a snapshot; serialised as ``manifest.json``."""

    snapshot_id: str
    sha256: str
    rows: int
    duplicates_dropped: int
    min_ts: str
    max_ts: str
    event_counts: dict[str, int]
    users: int
    items: int
    pyarrow_version: str
    duckdb_version: str

    def to_json(self) -> str:
        """Serialise as stable, sorted, indented JSON."""
        return json.dumps(asdict(self), indent=2, sort_keys=True)


def _sha256(path: Path) -> str:
    """SHA-256 of a file, read in 1 MiB chunks."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def create_snapshot(root: Path) -> tuple[Path, Manifest]:
    """Deduplicate, sort and freeze the store into a content-addressed snapshot.

    Writes ``snapshots/<id>/events.parquet`` and ``manifest.json``, points
    ``LATEST`` at it, and returns the directory and manifest. Raises
    ``SystemExit`` if the store is empty.
    """
    store = OfflineStore(root)
    if not store.has_data():
        raise SystemExit(f"no events under {store.events_dir}. Run ingestion first.")

    columns = ", ".join(f'"{f.name}"' for f in EVENT_SCHEMA)
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    src = f"read_parquet('{store.glob}', hive_partitioning = false, union_by_name = true)"
    total = con.sql(f"SELECT count(*) FROM {src}").fetchall()[0][0]
    # Duplicates are the same event delivered twice; keep one deterministically.
    table = con.sql(
        f"""
        SELECT {columns} FROM {src}
        QUALIFY row_number() OVER (PARTITION BY event_id ORDER BY _source) = 1
        ORDER BY ts, event_id
        """
    ).to_arrow_table()
    # Normalise chunking so the bytes depend on content alone, not on how the
    # query engine happened to batch its output.
    table = table.cast(EVENT_SCHEMA).combine_chunks()

    snapshots = root / "snapshots"
    snapshots.mkdir(parents=True, exist_ok=True)
    tmp = snapshots / ".events.parquet.tmp"
    pq.write_table(table, tmp, row_group_size=SNAPSHOT_ROW_GROUP, **PARQUET_OPTIONS)
    digest = _sha256(tmp)
    snapshot_id = digest[:16]

    con.register("snap", table)
    counts = dict(con.sql("SELECT event_type, count(*) FROM snap GROUP BY 1 ORDER BY 1").fetchall())
    stats: Any = con.sql(
        "SELECT min(ts), max(ts), count(DISTINCT user_id), count(DISTINCT item_id) FROM snap"
    ).fetchall()[0]
    manifest = Manifest(
        snapshot_id=snapshot_id,
        sha256=digest,
        rows=table.num_rows,
        duplicates_dropped=int(total) - table.num_rows,
        min_ts=stats[0].isoformat(),
        max_ts=stats[1].isoformat(),
        event_counts={str(k): int(v) for k, v in counts.items()},
        users=int(stats[2]),
        items=int(stats[3]),
        pyarrow_version=pa.__version__,
        duckdb_version=duckdb.__version__,
    )

    directory = snapshots / snapshot_id
    if directory.exists():
        shutil.rmtree(directory)  # identical content by construction
    directory.mkdir()
    os.replace(tmp, directory / "events.parquet")
    (directory / "manifest.json").write_text(manifest.to_json() + "\n", encoding="utf-8")
    (snapshots / LATEST).write_text(snapshot_id + "\n", encoding="utf-8")
    return directory, manifest


def resolve_snapshot(root: Path, snapshot: str | None = None) -> Path:
    """Path to a snapshot directory. ``None`` means the one named in LATEST."""
    snapshots = root / "snapshots"
    if snapshot is None:
        pointer = snapshots / LATEST
        if not pointer.exists():
            raise SystemExit(f"no snapshot under {snapshots}. Run `make snapshot` first.")
        snapshot = pointer.read_text(encoding="utf-8").strip()
    directory = snapshots / snapshot
    if not (directory / "events.parquet").exists():
        raise SystemExit(f"snapshot {snapshot} not found under {snapshots}")
    return directory


def load_manifest(directory: Path) -> Manifest:
    """Read a snapshot's ``manifest.json``."""
    return Manifest(**json.loads((directory / "manifest.json").read_text(encoding="utf-8")))


def verify_snapshot(directory: Path) -> Manifest:
    """Refuse to train on a snapshot whose bytes no longer match its manifest."""
    manifest = load_manifest(directory)
    actual = _sha256(directory / "events.parquet")
    if actual != manifest.sha256:
        raise SystemExit(
            f"snapshot {directory.name} is corrupt: sha256 {actual} != {manifest.sha256}"
        )
    return manifest


def main() -> None:
    """CLI entry point: snapshot the offline store and print a summary."""
    parser = argparse.ArgumentParser(description="Snapshot the offline store")
    parser.add_argument("--root", type=Path, default=Path("data/offline"))
    args = parser.parse_args()
    directory, manifest = create_snapshot(args.root)
    print(f"wrote {directory}")
    print(f"  snapshot     {manifest.snapshot_id}")
    print(f"  rows         {manifest.rows}  (dropped {manifest.duplicates_dropped} duplicates)")
    print(f"  window       {manifest.min_ts} .. {manifest.max_ts}")
    for key, value in manifest.event_counts.items():
        print(f"  {key:12s} {value}")


if __name__ == "__main__":
    main()
