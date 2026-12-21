"""Tests for the feature writer and snapshot bootstrap."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import pytest
from prometheus_client import REGISTRY

from helpers import impression, outcome, snapshot_from_events
from ranker.common.metrics import FEATURE_STORE_MAXMEMORY, FEATURE_STORE_MEMORY
from ranker.ingestion.features import FeatureWriter, kafka_start, snapshot_events
from ranker.ingestion.sources import FileSource
from ranker.ingestion.validate import Validator
from ranker.online.store import MemoryFeatureStore

EVENTS = [
    impression("imp1", "u1", "a", "2026-05-01T10:00:00Z", "r1"),
    outcome("v1", "view", "u1", "a", "2026-05-01T10:01:00Z"),
    outcome("v2", "add_to_cart", "u1", "b", "2026-05-01T10:02:00Z"),
    outcome("v3", "view", "u2", "a", "2026-05-01T11:00:00Z"),
]


class FakeStore:
    """The writer-facing part of ``RedisFeatureStore`` over a ``MemoryFeatureStore``."""

    def __init__(self) -> None:
        """Start with no reference instant and no heartbeats."""
        self.ref: float | None = None
        self.memory: MemoryFeatureStore | None = None
        self.beats: list[float] = []

    async def init_ref(self, default: Any) -> float:
        """Set the reference once."""
        if self.memory is None:
            self.memory = MemoryFeatureStore(default)
            self.ref = self.memory.ref
        assert self.ref is not None
        return self.ref

    async def apply_many(self, events: Iterable[Mapping[str, Any]]) -> int:
        """Apply events; the number that were new."""
        assert self.memory is not None
        return self.memory.apply_all(events)

    async def heartbeat(self, at: float) -> None:
        """Record a heartbeat."""
        self.beats.append(at)

    async def memory_use(self) -> tuple[int, int]:
        """A fixed memory reading: 300 bytes used of 1,000."""
        return 300, 1_000


def _write(path: Path, rows: list[Any]) -> None:
    """Write JSON lines, passing strings through as-is."""
    path.write_text(
        "\n".join(r if isinstance(r, str) else json.dumps(r) for r in rows) + "\n",
        encoding="utf-8",
    )


@pytest.mark.asyncio
async def test_writer_applies_valid_events_and_skips_the_rest(tmp_path: Path) -> None:
    """Valid events reach the store once; malformed lines and redeliveries are counted."""
    path = tmp_path / "events.jsonl"
    _write(path, [*EVENTS, "{not json", EVENTS[1]])
    store = FakeStore()
    stats = await FeatureWriter(FileSource(path), store, Validator(), batch_size=2).run()  # type: ignore[arg-type]
    assert (stats.received, stats.applied, stats.duplicates, stats.rejected) == (6, 4, 1, 1)
    assert store.memory is not None
    user = store.memory.user("u1")
    assert user is not None and user.history == ("b", "a") and user.total == 2


@pytest.mark.asyncio
async def test_writer_heartbeats_at_most_once_per_interval(tmp_path: Path) -> None:
    """Every poll within one ``heartbeat_s`` interval records a single heartbeat."""
    path = tmp_path / "events.jsonl"
    _write(path, EVENTS)
    store = FakeStore()
    writer = FeatureWriter(FileSource(path), store, Validator(), batch_size=1, heartbeat_s=3600)  # type: ignore[arg-type]
    await writer.run()
    assert len(store.beats) == 1


@pytest.mark.asyncio
async def test_heartbeat_reports_the_store_memory(tmp_path: Path) -> None:
    """Each heartbeat sets the store's used and maximum memory gauges."""
    path = tmp_path / "events.jsonl"
    _write(path, EVENTS)
    FEATURE_STORE_MEMORY.set(0)
    FEATURE_STORE_MAXMEMORY.set(0)
    await FeatureWriter(FileSource(path), FakeStore(), Validator()).run()  # type: ignore[arg-type]
    used = REGISTRY.get_sample_value("ranker_feature_store_memory_bytes")
    limit = REGISTRY.get_sample_value("ranker_feature_store_maxmemory_bytes")
    assert (used, limit) == (300, 1_000)


@pytest.mark.parametrize(
    ("from_beginning", "store_empty", "bootstrapped", "expected"),
    [
        (False, False, False, None),
        (False, True, False, "beginning"),
        (False, True, True, None),
        (True, False, False, "beginning"),
    ],
)
def test_kafka_start_replays_into_an_empty_store(
    from_beginning: bool, store_empty: bool, bootstrapped: bool, expected: str | None
) -> None:
    """The topic is replayed when asked, or when the store is empty and no snapshot fills it."""
    got = kafka_start(
        from_beginning=from_beginning, store_empty=store_empty, bootstrapped=bootstrapped
    )
    assert got == expected


def test_snapshot_events_are_complete_and_ordered(tmp_path: Path) -> None:
    """Bootstrap reads every snapshot event, oldest first, with context."""
    batches = list(snapshot_events(snapshot_from_events(tmp_path, EVENTS), batch=3))
    events = [e for batch in batches for e in batch]
    assert [len(b) for b in batches] == [3, 1]
    assert [e["event_id"] for e in events] == ["imp1", "v1", "v2", "v3"]
    assert events[1]["context"] == {"locale": "en-US"}
