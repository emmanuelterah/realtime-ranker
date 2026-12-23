"""The feature writer filling an empty Redis store from event files in a bucket, then the
stream. Requires ``RANKER_REDIS_IT`` set to a Redis URL."""

from __future__ import annotations

import json
import os
import random
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import boto3
import pytest
from moto import mock_aws

from helpers import assert_store_matches, impression, outcome
from ranker.common.config import Settings
from ranker.ingestion.dead_letter import FileDeadLetter
from ranker.ingestion.features import build_parser, run
from ranker.ingestion.runner import IngestionRunner
from ranker.ingestion.sources import FileSource
from ranker.ingestion.validate import Validator
from ranker.offline.compact import compact
from ranker.offline.store import OfflineStore
from ranker.online.redis_store import RedisFeatureStore, connect
from ranker.online.store import MemoryFeatureStore
from ranker.sync.bucket import Bucket
from ranker.sync.ship import Shipper

pytestmark = pytest.mark.skipif(
    not os.environ.get("RANKER_REDIS_IT"),
    reason="set RANKER_REDIS_IT=redis://host:port/db with Redis running",
)

T0 = datetime(2026, 5, 1, tzinfo=UTC)
AS_OF = T0 + timedelta(days=7)
CUT = T0 + timedelta(days=4)


def _events() -> list[dict[str, Any]]:
    """Impressions and interactions over six days, oldest first."""
    rng = random.Random(5)
    events = []
    for n in range(240):
        ts = (T0 + timedelta(seconds=rng.randrange(6 * 86_400))).isoformat()
        user, item = f"u{rng.randrange(6)}", f"i{rng.randrange(15)}"
        if rng.random() < 0.6:
            events.append(impression(f"e{n}", user, item, ts, f"r{n}"))
        else:
            kind = rng.choice(["view", "add_to_cart", "transaction"])
            events.append(outcome(f"e{n}", kind, user, item, ts))
    return sorted(events, key=lambda e: (e["ts"], e["event_id"]))


def _jsonl(path: Path, events: list[dict[str, Any]]) -> Path:
    """Write ``events`` as JSON lines."""
    path.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
    return path


@pytest.fixture(name="bucket")
def fixture_bucket(monkeypatch: pytest.MonkeyPatch) -> Iterator[Bucket]:
    """An empty bucket in a mocked S3, named in the sync settings."""
    monkeypatch.setenv("RANKER_SYNC_BUCKET", "artifacts")
    monkeypatch.setenv("RANKER_SYNC_PREFIX", "ranker/")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket="artifacts")
        yield Bucket(client, "artifacts", "ranker/")


@pytest.mark.asyncio
async def test_a_lagging_bucket_and_the_stream_fill_the_store_exactly(
    bucket: Bucket, tmp_path: Path
) -> None:
    """Event files shipped up to day 4 plus a stream from day 3 give the features of all
    events written once; a restart with the same flags neither fills nor counts again."""
    events = _events()
    root = tmp_path / "offline"
    IngestionRunner(
        FileSource(_jsonl(tmp_path / "all.jsonl", events)),
        OfflineStore(root),
        Validator(),
        FileDeadLetter(root / "dlq.jsonl"),
        batch_size=40,
    ).run()
    Shipper(bucket, root / "events", "logs/events/", "*.parquet", delete=False).push()
    for key in bucket.listing("logs/events/"):
        day = key.split("dt=")[1][:10]
        if day >= CUT.date().isoformat():
            bucket.delete(key)
    overlap = (CUT - timedelta(days=1)).isoformat()
    stream = _jsonl(tmp_path / "stream.jsonl", [e for e in events if e["ts"] >= overlap])
    prefix = f"test-{uuid.uuid4().hex[:8]}"
    url = os.environ["RANKER_REDIS_IT"]
    argv = ["--redis-url", url, "--prefix", prefix, "--bootstrap-bucket", "logs/events/"]
    argv += ["file", "--input", str(stream)]
    first = await run(build_parser(Settings()).parse_args(argv))
    again = await run(build_parser(Settings()).parse_args(argv))
    memory = MemoryFeatureStore(T0)
    memory.apply_all({**e, "ts": datetime.fromisoformat(e["ts"])} for e in events)
    store = RedisFeatureStore(connect(url), prefix=prefix, timeout_s=1.0)
    try:
        assert first.applied > 0 and first.duplicates > 0
        assert (again.applied, again.duplicates) == (0, again.received)
        users, items = [f"u{n}" for n in range(6)], [f"i{n}" for n in range(15)]
        await assert_store_matches(store, memory, users, items, AS_OF)
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_the_compacted_copy_and_later_files_fill_the_store_exactly(
    bucket: Bucket, tmp_path: Path
) -> None:
    """A compaction of the first four days, the files shipped after it and a stream from
    day 3 give the features of all events written once."""
    events = _events()
    early = [e for e in events if e["ts"] < CUT.isoformat()]
    for name, part in (("early", early), ("late", [e for e in events if e not in early])):
        root = tmp_path / name
        IngestionRunner(
            FileSource(_jsonl(tmp_path / f"{name}.jsonl", part)),
            OfflineStore(root),
            Validator(),
            FileDeadLetter(root / "dlq.jsonl"),
            batch_size=40,
        ).run()
        Shipper(bucket, root / "events", "logs/events/", "*.parquet", delete=False).push()
        if name == "early":
            assert compact(bucket, "logs/events/", "logs/compacted/", tmp_path / "c", margin_s=0)
            time.sleep(1.1)
    overlap = (CUT - timedelta(days=1)).isoformat()
    stream = _jsonl(tmp_path / "stream.jsonl", [e for e in events if e["ts"] >= overlap])
    prefix = f"test-{uuid.uuid4().hex[:8]}"
    url = os.environ["RANKER_REDIS_IT"]
    argv = ["--redis-url", url, "--prefix", prefix, "--bootstrap-bucket", "logs/events/"]
    argv += ["--compacted", "logs/compacted/", "file", "--input", str(stream)]
    await run(build_parser(Settings()).parse_args(argv))
    memory = MemoryFeatureStore(T0)
    memory.apply_all({**e, "ts": datetime.fromisoformat(e["ts"])} for e in events)
    store = RedisFeatureStore(connect(url), prefix=prefix, timeout_s=1.0)
    try:
        users, items = [f"u{n}" for n in range(6)], [f"i{n}" for n in range(15)]
        await assert_store_matches(store, memory, users, items, AS_OF)
    finally:
        await store.close()
