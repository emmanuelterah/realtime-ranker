"""End-to-end against a real broker. Runs when Redpanda is up:

docker compose up -d redpanda
RANKER_KAFKA_IT=1 uv run pytest tests/integration/test_kafka.py
"""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path

import pytest
from confluent_kafka import Producer

from ranker.ingestion.dead_letter import KafkaDeadLetter
from ranker.ingestion.producer import ensure_topics, replay
from ranker.ingestion.runner import IngestionRunner
from ranker.ingestion.sources import KafkaSource
from ranker.ingestion.validate import Validator
from ranker.offline.snapshot import create_snapshot
from ranker.offline.store import OfflineStore

pytestmark = pytest.mark.skipif(
    not os.environ.get("RANKER_KAFKA_IT"), reason="set RANKER_KAFKA_IT=1 with Redpanda running"
)

BOOTSTRAP = os.environ.get("RANKER_KAFKA_BOOTSTRAP", "localhost:19092")


def _run(root: Path, topic: str, group: str, start: str | None = None) -> int:
    """Consume ``topic`` into ``root`` until idle and return how many events were accepted."""
    runner = IngestionRunner(
        KafkaSource.connect(BOOTSTRAP, topic, group, start),
        OfflineStore(root),
        Validator(),
        KafkaDeadLetter(Producer({"bootstrap.servers": BOOTSTRAP}), f"{topic}.dlq"),
        batch_size=50,
    )
    return runner.run(idle_timeout_s=15).accepted


def test_at_least_once_roundtrip(tmp_path: Path) -> None:
    """Produce, consume, resume and replay: no loss, no duplicates in the snapshot."""
    topic = f"it-{uuid.uuid4().hex[:8]}"
    ensure_topics(BOOTSTRAP, [topic, f"{topic}.dlq"])
    src = tmp_path / "events.jsonl"
    src.write_text(
        "\n".join(
            json.dumps(
                {
                    "schema_version": 2,
                    "event_id": f"e{i}",
                    "event_type": "view",
                    "user_id": f"u{i % 7}",
                    "item_id": f"i{i % 11}",
                    "ts": "2026-05-01T00:00:00Z",
                }
            )
            for i in range(200)
        )
        + "\n{bad json\n",
        encoding="utf-8",
    )
    assert replay(Producer({"bootstrap.servers": BOOTSTRAP}), src, topic) == 201

    root = tmp_path / "store"
    group = f"g-{topic}"
    assert _run(root, topic, group) == 200
    assert _run(root, topic, group) == 0  # offsets were committed
    first = create_snapshot(root)[1]

    assert _run(root, topic, group, start="beginning") == 200  # replay
    second = create_snapshot(root)[1]
    assert second.rows == 200
    assert second.sha256 == first.sha256
