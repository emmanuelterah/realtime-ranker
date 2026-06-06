"""Dead-letter sinks: rejected payloads are kept, never silently dropped.

Each record carries the reason, a detail string, the source position and the
original payload, so a fix can be followed by a targeted replay.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from ranker.ingestion.sources import Message
from ranker.ingestion.validate import Rejection


def _record(message: Message, rejection: Rejection) -> dict[str, Any]:
    return {
        "reason": rejection.reason,
        "detail": rejection.detail,
        "source": message.source,
        "payload": message.value.decode("utf-8", errors="replace"),
        "rejected_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
    }


class DeadLetterSink(Protocol):
    def add(self, message: Message, rejection: Rejection) -> None: ...
    def flush(self) -> None: ...
    def close(self) -> None: ...


class FileDeadLetter:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._pending: list[str] = []

    def add(self, message: Message, rejection: Rejection) -> None:
        self._pending.append(json.dumps(_record(message, rejection), separators=(",", ":")))

    def flush(self) -> None:
        if not self._pending:
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write("\n".join(self._pending) + "\n")
        self._pending.clear()

    def close(self) -> None:
        self.flush()


class KafkaDeadLetter:
    """Produces rejected payloads to ``<topic>.dlq`` keyed by reason."""

    def __init__(self, producer: Any, topic: str) -> None:
        self._producer = producer
        self._topic = topic

    def add(self, message: Message, rejection: Rejection) -> None:
        self._producer.produce(
            self._topic,
            key=rejection.reason.encode(),
            value=json.dumps(_record(message, rejection)).encode(),
        )

    def flush(self) -> None:
        # Must be durable before the source offsets are committed.
        remaining = self._producer.flush(10)
        if remaining:
            raise RuntimeError(f"{remaining} dead-letter messages not delivered")

    def close(self) -> None:
        self.flush()
