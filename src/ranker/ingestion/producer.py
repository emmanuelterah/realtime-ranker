"""Replay a JSONL event file into Kafka/Redpanda.

Keyed by ``user_id`` so one user's events stay in order on one partition.
``--rate`` throttles to a target events/second to simulate live traffic.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any


def replay(
    producer: Any,
    path: Path,
    topic: str,
    *,
    rate: float | None = None,
    limit: int | None = None,
) -> int:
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
                key = b""  # still sent: the consumer will dead-letter it
            while True:
                try:
                    producer.produce(topic, key=key, value=raw)
                    break
                except BufferError:
                    producer.poll(0.1)  # local queue full: let it drain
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
