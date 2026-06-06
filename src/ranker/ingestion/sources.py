"""Event sources.

A source yields batches of raw messages and is told, after the batch has been
durably written, which messages to commit. Committing only after the write is
what makes ingestion at-least-once: a crash between write and commit replays
the batch, never loses it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from ranker.common.logging import get_logger


@dataclass(frozen=True, slots=True)
class Message:
    value: bytes
    source: str  # stable position id, also used for idempotent file names
    partition: int = 0
    offset: int = 0


class Source(Protocol):
    exhausted: bool

    def poll(self, max_messages: int, timeout_s: float) -> list[Message]: ...
    def commit(self, messages: list[Message]) -> None: ...
    def close(self) -> None: ...


class FileSource:
    """JSON lines from a file. Position = line number (1-based)."""

    def __init__(self, path: Path, start_line: int = 1) -> None:
        self._path = path
        self._fh = path.open("rb")
        self._line = 0
        self.exhausted = False
        while self._line < start_line - 1 and self._fh.readline():
            self._line += 1

    def poll(self, max_messages: int, timeout_s: float = 0.0) -> list[Message]:
        out: list[Message] = []
        while len(out) < max_messages:
            raw = self._fh.readline()
            if not raw:
                self.exhausted = True
                break
            self._line += 1
            raw = raw.strip()
            if raw:
                out.append(Message(raw, f"file:{self._path.name}:{self._line}", 0, self._line))
        return out

    def commit(self, messages: list[Message]) -> None:
        return None  # files are replayed from a line number, not committed

    def close(self) -> None:
        self._fh.close()


class KafkaSource:
    """Kafka/Redpanda consumer with manual, post-write commits.

    ``consumer`` is a ``confluent_kafka.Consumer`` (or anything with the same
    ``subscribe/consume/commit/close`` methods, which is how it is tested).
    Replay: ``start="beginning"`` or an integer offset rewinds every assigned
    partition; ``None`` resumes from the group's committed offsets.
    """

    def __init__(
        self,
        consumer: Any,
        topic: str,
        start: str | int | None = None,
        partition_factory: Callable[..., Any] | None = None,
        offset_beginning: int = -2,
    ) -> None:
        self._consumer = consumer
        self._topic = topic
        self._start = start
        self._tp = partition_factory
        self._offset_beginning = offset_beginning
        self.exhausted = False  # a stream is never exhausted; the runner idles out
        consumer.subscribe([topic], on_assign=self._on_assign)

    @classmethod
    def connect(
        cls,
        bootstrap: str,
        topic: str,
        group: str,
        start: str | int | None = None,
    ) -> KafkaSource:
        from confluent_kafka import OFFSET_BEGINNING, Consumer, TopicPartition

        consumer = Consumer(
            {
                "bootstrap.servers": bootstrap,
                "group.id": group,
                "enable.auto.commit": False,
                "auto.offset.reset": "earliest",
                "enable.partition.eof": False,
            }
        )
        return cls(consumer, topic, start, TopicPartition, OFFSET_BEGINNING)

    def _on_assign(self, consumer: Any, partitions: list[Any]) -> None:
        if self._start is None:
            return
        offset = self._offset_beginning if self._start == "beginning" else int(self._start)
        for tp in partitions:
            tp.offset = offset
        get_logger().info(
            "kafka partitions rewound",
            extra={"fields": {"topic": self._topic, "offset": self._start, "n": len(partitions)}},
        )
        consumer.assign(partitions)

    def poll(self, max_messages: int, timeout_s: float) -> list[Message]:
        out: list[Message] = []
        for msg in self._consumer.consume(num_messages=max_messages, timeout=timeout_s):
            if msg.error():
                get_logger().warning("kafka error", extra={"fields": {"error": str(msg.error())}})
                continue
            out.append(
                Message(
                    msg.value(),
                    f"kafka:{msg.topic()}:{msg.partition()}:{msg.offset()}",
                    msg.partition(),
                    msg.offset(),
                )
            )
        return out

    def commit(self, messages: list[Message]) -> None:
        if not messages:
            return
        highest: dict[int, int] = {}
        for m in messages:
            highest[m.partition] = max(highest.get(m.partition, -1), m.offset)
        # Kafka commits the *next* offset to read.
        factory = self._tp or _default_tp
        offsets = [factory(self._topic, p, o + 1) for p, o in sorted(highest.items())]
        self._consumer.commit(offsets=offsets, asynchronous=False)

    def close(self) -> None:
        self._consumer.close()


def _default_tp(topic: str, partition: int, offset: int) -> Any:
    from confluent_kafka import TopicPartition

    return TopicPartition(topic, partition, offset)
