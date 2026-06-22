"""Replay a JSONL file into Kafka."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from confluent_kafka import KafkaError, KafkaException
from confluent_kafka.admin import AdminClient, NewTopic


def replay(
    producer: Any,
    path: Path,
    topic: str,
    *,
    rate: float | None = None,
    limit: int | None = None,
) -> int:
    """Produce each line to ``topic`` keyed by ``user_id``; return the number sent."""
    sent = 0
    started = time.monotonic()
    with path.open("rb") as fh:
        for raw in fh:
            raw = raw.strip()
            if not raw:
                continue
            try:
                key = str(json.loads(raw).get("user_id", "")).encode()
            except (json.JSONDecodeError, AttributeError):
                key = b""
            while True:
                try:
                    producer.produce(topic, key=key, value=raw)
                    break
                except BufferError:
                    producer.poll(0.1)
            producer.poll(0)
            sent += 1
            if rate:
                ahead = sent / rate - (time.monotonic() - started)
                if ahead > 0:
                    time.sleep(ahead)
            if limit is not None and sent >= limit:
                break
    remaining = producer.flush(30)
    if remaining:
        raise RuntimeError(f"{remaining} messages not delivered")
    return sent


def ensure_topics(bootstrap: str, topics: list[str], partitions: int = 3) -> None:
    """Create topics if missing. Brokers may have auto-creation disabled."""
    admin = AdminClient({"bootstrap.servers": bootstrap})
    futures = admin.create_topics(
        [NewTopic(t, num_partitions=partitions, replication_factor=1) for t in topics]
    )
    for topic, future in futures.items():
        try:
            future.result(timeout=15)
        except KafkaException as exc:
            if exc.args[0].code() != KafkaError.TOPIC_ALREADY_EXISTS:
                raise RuntimeError(f"could not create topic {topic}: {exc}") from exc
