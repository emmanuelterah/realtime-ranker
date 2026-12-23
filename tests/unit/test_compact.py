"""Tests for compacting the shipped event files and reading the compacted copy."""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import boto3
import pytest
from moto import mock_aws

from helpers import impression, outcome
from ranker.ingestion.dead_letter import FileDeadLetter
from ranker.ingestion.features import bucket_events
from ranker.ingestion.runner import IngestionRunner
from ranker.ingestion.sources import FileSource
from ranker.ingestion.validate import Validator
from ranker.offline.compact import compact
from ranker.offline.store import OfflineStore
from ranker.sync.bucket import Bucket
from ranker.sync.compacted import latest
from ranker.sync.ship import Shipper

T0 = datetime(2026, 5, 1, tzinfo=UTC)


@pytest.fixture(name="bucket")
def fixture_bucket() -> Iterator[Bucket]:
    """An empty bucket in a mocked S3."""
    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket="artifacts")
        yield Bucket(client, "artifacts", "ranker/")


def _events(first: int, count: int, day: int) -> list[dict[str, Any]]:
    """``count`` events numbered from ``first``, on day ``day`` after ``T0``."""
    out = []
    for n in range(first, first + count):
        ts = (T0 + timedelta(days=day, minutes=n)).isoformat()
        if n % 3:
            out.append(impression(f"e{n}", f"u{n % 4}", f"i{n % 5}", ts, f"r{n}"))
        else:
            out.append(outcome(f"e{n}", "view", f"u{n % 4}", f"i{n % 5}", ts))
    return out


def _ship(bucket: Bucket, tmp: Path, name: str, events: list[dict[str, Any]]) -> None:
    """Ingest ``events`` into a fresh offline store and ship its files."""
    root = tmp / name
    source = root / "events.jsonl"
    source.parent.mkdir(parents=True)
    source.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
    IngestionRunner(
        FileSource(source),
        OfflineStore(root),
        Validator(),
        FileDeadLetter(root / "dlq.jsonl"),
        batch_size=10,
    ).run()
    Shipper(bucket, root / "events", "logs/events/", "*.parquet", delete=False).push()


def _ids(batches: Iterator[list[dict[str, Any]]]) -> list[str]:
    """Event ids in order."""
    return [e["event_id"] for batch in batches for e in batch]


def test_compaction_covers_everything_and_readers_add_what_came_after(
    bucket: Bucket, tmp_path: Path
) -> None:
    """A reader of the compacted copy plus later files sees every event once, oldest first,
    and downloads only the files shipped after the watermark."""
    assert compact(bucket, "logs/events/", "logs/compacted/", tmp_path / "c0") is None
    _ship(bucket, tmp_path, "early", _events(0, 30, day=0))
    first = compact(bucket, "logs/events/", "logs/compacted/", tmp_path / "c1", margin_s=0)
    assert first is not None and first.events == 30 and first.files == 3
    time.sleep(1.1)
    _ship(bucket, tmp_path, "late", _events(30, 20, day=1) + _events(25, 5, day=0))
    scratch = tmp_path / "read"
    scratch.mkdir()
    ids = _ids(bucket_events(bucket, "logs/events/", scratch, "logs/compacted/"))
    assert len(ids) == len(set(ids)) == 50
    assert len(list((scratch / "events").rglob("*.parquet"))) == 3
    plain = tmp_path / "plain"
    plain.mkdir()
    assert _ids(bucket_events(bucket, "logs/events/", plain)) == ids


def test_each_compaction_builds_on_the_last_and_keeps_one_behind(
    bucket: Bucket, tmp_path: Path
) -> None:
    """A second compaction adds the new files to the first's events; a third deletes the
    first's file but keeps the second's for readers of the old manifest."""
    _ship(bucket, tmp_path, "a", _events(0, 10, day=0))
    one = compact(bucket, "logs/events/", "logs/compacted/", tmp_path / "c1", margin_s=0)
    time.sleep(1.1)
    _ship(bucket, tmp_path, "b", _events(10, 10, day=1))
    two = compact(bucket, "logs/events/", "logs/compacted/", tmp_path / "c2", margin_s=0)
    assert one is not None and two is not None and two.events == 20
    time.sleep(1.1)
    three = compact(bucket, "logs/events/", "logs/compacted/", tmp_path / "c3", margin_s=0)
    assert three is not None and three.events == 20
    assert latest(bucket, "logs/compacted/") == three
    kept = set(bucket.listing("logs/compacted/"))
    assert kept == {three.key, two.key, "ranker/logs/compacted/LATEST.json"}
