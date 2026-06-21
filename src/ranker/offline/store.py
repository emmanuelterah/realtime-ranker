"""Date-partitioned Parquet event store.

Layout (hive-style, so DuckDB/Spark/pyarrow all read it natively)::

    <root>/events/dt=2026-05-04/part-<batch_id>.parquet

Writes are idempotent: a batch's file name is derived from the source
positions it contains (file line numbers or Kafka offsets), and files are
written to a temp name then renamed. Replaying the same input after a crash
overwrites the same files instead of duplicating rows. Duplicates that still
slip through (the same event sent twice by a producer) are removed when a
snapshot is taken.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from ranker.common.schemas import Event

EVENT_SCHEMA = pa.schema(
    [
        pa.field("schema_version", pa.int16(), nullable=False),
        pa.field("event_id", pa.string(), nullable=False),
        pa.field("event_type", pa.string(), nullable=False),
        pa.field("user_id", pa.string(), nullable=False),
        pa.field("item_id", pa.string(), nullable=False),
        pa.field("ts", pa.timestamp("us", tz="UTC"), nullable=False),
        pa.field("request_id", pa.string()),
        pa.field("position", pa.int16()),
        pa.field("surface", pa.string()),
        pa.field("model_version", pa.string()),
        pa.field("device", pa.string()),
        pa.field("locale", pa.string()),
        pa.field("context", pa.string()),  # canonical JSON of the full context
    ]
)

# Lineage columns: present in the store, dropped from snapshots.
STORE_SCHEMA = EVENT_SCHEMA.append(pa.field("_source", pa.string(), nullable=False)).append(
    pa.field("_ingested_at", pa.timestamp("us", tz="UTC"), nullable=False)
)

PARQUET_OPTIONS = {"compression": "zstd", "use_dictionary": True, "write_statistics": True}


@dataclass(frozen=True, slots=True)
class StoredEvent:
    """A validated event plus the source position it came from."""

    event: Event
    source: str  # e.g. "file:events.jsonl:42" or "kafka:topic:0:1234"


def event_row(event: Event) -> dict[str, object]:
    """Flatten an ``Event`` into a row matching ``EVENT_SCHEMA``."""
    context = dict(event.context)
    return {
        "schema_version": event.schema_version,
        "event_id": event.event_id,
        "event_type": str(event.event_type),
        "user_id": event.user_id,
        "item_id": event.item_id,
        "ts": event.ts,
        "request_id": event.request_id,
        "position": event.position,
        "surface": event.surface,
        "model_version": event.model_version,
        "device": _opt_str(context.get("device")),
        "locale": _opt_str(context.get("locale")),
        "context": json.dumps(context, sort_keys=True, separators=(",", ":"), default=str),
    }


def _opt_str(value: object) -> str | None:
    """``str(value)``, keeping ``None`` as ``None``."""
    return None if value is None else str(value)


def batch_id(sources: Sequence[str]) -> str:
    """Deterministic id for a batch: the same source positions always give the same id."""
    digest = hashlib.sha1("\n".join(sorted(sources)).encode("utf-8")).hexdigest()
    return digest[:16]


class OfflineStore:
    """The date-partitioned Parquet event store rooted at ``root``."""

    def __init__(self, root: Path) -> None:
        """Use ``root`` as the store root; events live under ``root/events``."""
        self.root = root
        self.events_dir = root / "events"

    @property
    def glob(self) -> str:
        """Glob pattern matching every event file, for DuckDB or pyarrow."""
        return str(self.events_dir / "dt=*" / "*.parquet")

    def has_data(self) -> bool:
        """True if at least one event file exists."""
        return any(self.events_dir.glob("dt=*/*.parquet"))

    def write(
        self, batch: Sequence[StoredEvent], ingested_at: datetime | None = None
    ) -> list[Path]:
        """Write one batch, split by event date. Returns the files written."""
        if not batch:
            return []
        now = ingested_at or datetime.now(UTC)
        name = f"part-{batch_id([s.source for s in batch])}.parquet"

        by_day: dict[str, list[dict[str, object]]] = defaultdict(list)
        for stored in batch:
            row = event_row(stored.event)
            row["_source"] = stored.source
            row["_ingested_at"] = now
            by_day[stored.event.ts.astimezone(UTC).strftime("%Y-%m-%d")].append(row)

        written: list[Path] = []
        for day in sorted(by_day):
            directory = self.events_dir / f"dt={day}"
            directory.mkdir(parents=True, exist_ok=True)
            target = directory / name
            tmp = directory / f".{name}.tmp"
            table = pa.Table.from_pylist(by_day[day], schema=STORE_SCHEMA)
            pq.write_table(table, tmp, **PARQUET_OPTIONS)
            os.replace(tmp, target)
            written.append(target)
        return written
