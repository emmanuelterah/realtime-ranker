"""Tests for the ingestion runner, offline store and snapshots."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from pathlib import Path

import pyarrow.parquet as pq
import pytest
from prometheus_client import REGISTRY

from ranker.ingestion.dead_letter import FileDeadLetter
from ranker.ingestion.runner import IngestionRunner
from ranker.ingestion.sources import FileSource, Message
from ranker.ingestion.validate import Validator
from ranker.offline.snapshot import create_snapshot, resolve_snapshot, verify_snapshot
from ranker.offline.store import OfflineStore


def _event(i: int, day: int = 1, **overrides: object) -> dict[str, object]:
    """A valid view event; ``i`` varies the id, user, item and second."""
    base: dict[str, object] = {
        "schema_version": 2,
        "event_id": f"e{i}",
        "event_type": "view",
        "user_id": f"u{i % 3}",
        "item_id": f"i{i % 5}",
        "ts": f"2026-05-{day:02d}T12:00:{i % 60:02d}Z",
        "surface": "home_feed",
        "context": {"locale": "en-US", "device": "mobile"},
    }
    base.update(overrides)
    return base


def _write_jsonl(path: Path, lines: list[str]) -> Path:
    """Write lines to ``path`` and return it."""
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _ingest(src: Path, root: Path, batch_size: int = 4) -> IngestionRunner:
    """Ingest ``src`` into a store at ``root`` and return the finished runner."""
    runner = IngestionRunner(
        FileSource(src),
        OfflineStore(root),
        Validator(),
        FileDeadLetter(root / "dead_letter.jsonl"),
        batch_size=batch_size,
    )
    runner.run()
    return runner


@pytest.fixture(name="mixed")
def fixture_mixed(tmp_path: Path) -> Path:
    """An input with valid events, a malformed line, a contract violation and a duplicate."""
    lines = [json.dumps(_event(i, day=1 + i % 2)) for i in range(10)]
    lines += [
        "{broken",
        json.dumps(_event(99, event_type="impression")),  # no request_id/position
        json.dumps(_event(3)),  # duplicate of e3
    ]
    return _write_jsonl(tmp_path / "events.jsonl", lines)


def test_file_ingestion_routes_everything(mixed: Path, tmp_path: Path) -> None:
    """Each kind of input ends up accepted, dead-lettered or dropped as a duplicate."""
    root = tmp_path / "store"
    stats = _ingest(mixed, root).stats

    assert stats.received == 13
    assert stats.accepted == 10
    assert stats.duplicates == 1
    assert stats.rejected == {"malformed_json": 1, "impression_contract": 1}

    days = sorted(p.name for p in (root / "events").iterdir())
    assert days == ["dt=2026-05-01", "dt=2026-05-02"]

    dead = [json.loads(line) for line in (root / "dead_letter.jsonl").read_text().splitlines()]
    assert {d["reason"] for d in dead} == {"malformed_json", "impression_contract"}
    assert all(d["source"].startswith("file:events.jsonl:") for d in dead)
    assert any(d["payload"] == "{broken" for d in dead)


def test_store_rows_carry_lineage(mixed: Path, tmp_path: Path) -> None:
    """Stored rows keep their source position and flattened context."""
    root = tmp_path / "store"
    _ingest(mixed, root)
    table = pq.read_table(next((root / "events" / "dt=2026-05-01").glob("*.parquet")))
    row = table.to_pylist()[0]
    assert row["_source"].startswith("file:events.jsonl:")
    assert row["locale"] == "en-US"
    assert row["device"] == "mobile"
    assert json.loads(row["context"]) == {"device": "mobile", "locale": "en-US"}


def test_replay_is_idempotent(mixed: Path, tmp_path: Path) -> None:
    """Re-ingesting the same input rewrites the same files and snapshot."""
    root = tmp_path / "store"
    _ingest(mixed, root)
    files_before = sorted((root / "events").rglob("*.parquet"))
    _, first = create_snapshot(root)

    _ingest(mixed, root)
    assert sorted((root / "events").rglob("*.parquet")) == files_before
    _, second = create_snapshot(root)
    assert second.sha256 == first.sha256
    assert second.rows == 10


def test_snapshot_dedupes_overlapping_batches(mixed: Path, tmp_path: Path) -> None:
    """Different batch boundaries create duplicates that the snapshot removes."""
    root = tmp_path / "store"
    _ingest(mixed, root, batch_size=4)
    _ingest(mixed, root, batch_size=5)
    _, manifest = create_snapshot(root)
    assert manifest.rows == 10
    assert manifest.duplicates_dropped == 10


def test_snapshot_is_content_addressed_and_verified(mixed: Path, tmp_path: Path) -> None:
    """The snapshot id is its hash, and tampering is detected."""
    root = tmp_path / "store"
    _ingest(mixed, root)
    directory, manifest = create_snapshot(root)
    assert directory.name == manifest.snapshot_id == manifest.sha256[:16]
    assert resolve_snapshot(root) == directory
    assert manifest.event_counts == {"view": 10}
    verify_snapshot(directory)

    data = directory / "events.parquet"
    data.write_bytes(data.read_bytes() + b"tamper")
    with pytest.raises(SystemExit, match="corrupt"):
        verify_snapshot(directory)


def test_same_content_same_hash_regardless_of_batching(mixed: Path, tmp_path: Path) -> None:
    """The snapshot hash depends on content, not on batch size."""
    a, b = tmp_path / "a", tmp_path / "b"
    _ingest(mixed, a, batch_size=2)
    _ingest(mixed, b, batch_size=100)
    assert create_snapshot(a)[1].sha256 == create_snapshot(b)[1].sha256


class FlakySource:
    """Fails the process after the store write but before the commit."""

    def __init__(self, messages: list[Message]) -> None:
        """Serve ``messages`` in order."""
        self._messages = messages
        self.exhausted = False
        self.committed: list[Message] = []

    def poll(self, max_messages: int, timeout_s: float) -> list[Message]:
        """Return the next ``max_messages`` messages."""
        del timeout_s
        out, self._messages = self._messages[:max_messages], self._messages[max_messages:]
        self.exhausted = not self._messages
        return out

    def commit(self, messages: list[Message]) -> None:
        """Fail, as if the process died before committing."""
        raise RuntimeError("crashed before commit")

    def rewind(self, seconds: float) -> None:
        """Never called."""
        raise AssertionError(seconds)

    def close(self) -> None:
        """Nothing to release."""
        return None


def test_commit_happens_after_durable_write(tmp_path: Path) -> None:
    """When commit fails, the batch is already on disk."""
    messages = [Message(json.dumps(_event(i)).encode(), f"kafka:t:0:{i}", 0, i) for i in range(3)]
    root = tmp_path / "store"
    runner = IngestionRunner(
        FlakySource(messages), OfflineStore(root), Validator(), FileDeadLetter(root / "dlq")
    )
    with pytest.raises(RuntimeError, match="before commit"):
        runner.run()
    assert len(list((root / "events").rglob("*.parquet"))) == 1


def test_ingestion_exports_liveness_freshness_and_flush_time(tmp_path: Path) -> None:
    """A run sets the heartbeat and commit times, the newest event time, and times flushes."""
    flushes = REGISTRY.get_sample_value("ranker_ingest_flush_seconds_count") or 0
    started = time.time()
    lines = [json.dumps(_event(i, day=3)) for i in range(6)]
    _ingest(_write_jsonl(tmp_path / "in.jsonl", lines), tmp_path / "store", batch_size=4)
    for name in (
        "ranker_ingest_heartbeat_timestamp_seconds",
        "ranker_ingest_commit_timestamp_seconds",
    ):
        assert (REGISTRY.get_sample_value(name) or 0) >= started
    newest = datetime(2026, 5, 3, 12, 0, 5, tzinfo=UTC).timestamp()
    assert REGISTRY.get_sample_value("ranker_ingest_newest_event_timestamp_seconds") == newest
    assert (REGISTRY.get_sample_value("ranker_ingest_flush_seconds_count") or 0) - flushes == 2
