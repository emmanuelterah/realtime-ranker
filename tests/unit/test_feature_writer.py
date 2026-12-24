"""Tests for the feature writer and snapshot bootstrap."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import pytest
from prometheus_client import REGISTRY
from redis.exceptions import ConnectionError as RedisConnectionError

from helpers import impression, outcome, snapshot_from_events
from ranker.common.metrics import FEATURE_STORE_MAXMEMORY, FEATURE_STORE_MEMORY
from ranker.ingestion.features import FeatureWriter, Recovery, kafka_start, snapshot_events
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

    async def primaries(self) -> frozenset[str]:
        """One primary that never changes."""
        return frozenset({"r1"})


class FlakyStore(FakeStore):
    """A store whose first ``failures`` writes raise a connection error."""

    def __init__(self, failures: int) -> None:
        """Fail the next ``failures`` writes."""
        super().__init__()
        self.failures = failures

    async def apply_many(self, events: Iterable[Mapping[str, Any]]) -> int:
        """Raise while failures remain, then apply."""
        if self.failures:
            self.failures -= 1
            raise RedisConnectionError("primary down")
        return await super().apply_many(events)


class FailoverStore(FakeStore):
    """A store whose primaries' replication IDs change from ``before`` to ``after`` once."""

    def __init__(self, before: set[str], after: set[str]) -> None:
        """Report ``before`` at the first check and ``after`` from then on."""
        super().__init__()
        self.ids = [frozenset(before), frozenset(after)]

    async def primaries(self) -> frozenset[str]:
        """``before`` once, then ``after``."""
        return self.ids.pop(0) if len(self.ids) > 1 else self.ids[0]


class RewindSource(FileSource):
    """A file source that records each rewind."""

    def __init__(self, path: Path) -> None:
        """Read ``path`` from the start."""
        super().__init__(path)
        self.rewinds: list[float] = []

    def rewind(self, seconds: float) -> None:
        """Record the rewind and start the file again."""
        self.rewinds.append(seconds)
        super().rewind(seconds)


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


@pytest.mark.asyncio
async def test_a_failed_write_is_retried_and_its_batch_lands_once(tmp_path: Path) -> None:
    """Connection errors within ``retry_s`` are retried; every event is applied once."""
    path = tmp_path / "events.jsonl"
    _write(path, EVENTS)
    store = FlakyStore(failures=2)
    stats = await FeatureWriter(
        RewindSource(path), store, Validator(), recovery=Recovery(retry_s=30)
    ).run()  # type: ignore[arg-type]
    assert (stats.retries, stats.applied, stats.duplicates) == (2, 4, 0)


@pytest.mark.asyncio
async def test_a_write_failing_past_the_retry_time_stops_the_writer(tmp_path: Path) -> None:
    """The error is raised once retrying would pass ``retry_s``."""
    path = tmp_path / "events.jsonl"
    _write(path, EVENTS)
    writer = FeatureWriter(
        RewindSource(path), FlakyStore(failures=99), Validator(), recovery=Recovery(retry_s=0.25)
    )  # type: ignore[arg-type]
    with pytest.raises(RedisConnectionError):
        await writer.run()
    assert writer.stats.retries == 1


@pytest.mark.asyncio
async def test_a_replaced_primary_replays_the_recent_stream(tmp_path: Path) -> None:
    """A replication ID not seen at the last check rewinds the source by ``rewind_s``."""
    path = tmp_path / "events.jsonl"
    _write(path, EVENTS)
    source = RewindSource(path)
    store = FailoverStore({"r1", "r2"}, {"r1", "r3"})
    stats = await FeatureWriter(
        source,
        store,
        Validator(),
        batch_size=2,
        heartbeat_s=0,
        recovery=Recovery(rewind_s=600),  # type: ignore[arg-type]
    ).run()
    assert (source.rewinds, stats.rewinds) == ([600], 1)
    assert (stats.applied, stats.duplicates) == (4, 4)


@pytest.mark.asyncio
async def test_a_primary_that_goes_away_does_not_replay(tmp_path: Path) -> None:
    """Fewer primaries, all known, cause no rewind."""
    path = tmp_path / "events.jsonl"
    _write(path, EVENTS)
    source = RewindSource(path)
    store = FailoverStore({"r1", "r2"}, {"r1"})
    stats = await FeatureWriter(source, store, Validator(), heartbeat_s=0).run()  # type: ignore[arg-type]
    assert (source.rewinds, stats.rewinds) == ([], 0)


def test_a_file_source_rewinds_to_its_start_line(tmp_path: Path) -> None:
    """Rewinding a file source delivers its lines again from the line it started at."""
    path = tmp_path / "events.jsonl"
    _write(path, EVENTS)
    source = FileSource(path, start_line=2)
    first = source.poll(10)
    source.rewind(60)
    assert [m.offset for m in source.poll(10)] == [m.offset for m in first] == [2, 3, 4]
    assert source.exhausted


@pytest.mark.parametrize(
    ("from_beginning", "store_empty", "expected"),
    [(False, False, None), (False, True, "beginning"), (True, False, "beginning")],
)
def test_kafka_start_replays_into_an_empty_store(
    from_beginning: bool, store_empty: bool, expected: str | None
) -> None:
    """The topic is replayed when asked, or when the store was empty at start."""
    assert kafka_start(from_beginning=from_beginning, store_empty=store_empty) == expected


def test_snapshot_events_are_complete_and_ordered(tmp_path: Path) -> None:
    """Bootstrap reads every snapshot event, oldest first, with context."""
    batches = list(snapshot_events(snapshot_from_events(tmp_path, EVENTS), batch=3))
    events = [e for batch in batches for e in batch]
    assert [len(b) for b in batches] == [3, 1]
    assert [e["event_id"] for e in events] == ["imp1", "v1", "v2", "v3"]
    assert events[1]["context"] == {"locale": "en-US"}
