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

from confluent_kafka import OFFSET_BEGINNING, Consumer, TopicPartition

from ranker.common.logging import get_logger


@dataclass(frozen=True, slots=True)
class Message:
    """One raw message and its position in the source."""

    value: bytes
    source: str  # stable position id, also used for idempotent file names
    partition: int = 0
    offset: int = 0


class Source(Protocol):
    """A stream of raw messages with explicit, post-write commits."""

    exhausted: bool

    def poll(self, max_messages: int, timeout_s: float) -> list[Message]:
        """Return up to ``max_messages`` messages, waiting at most ``timeout_s``."""

    def commit(self, messages: list[Message]) -> None:
        """Acknowledge messages that have been durably written."""

    def close(self) -> None:
        """Release the underlying file or connection."""


class FileSource:
    """JSON lines from a file. Position = line number (1-based)."""

    def __init__(self, path: Path, start_line: int = 1) -> None:
        """Open ``path`` and skip to ``start_line`` (1-based)."""
        self._path = path
        self._fh = path.open("rb")
        self._line = 0
        self.exhausted = False
        while self._line < start_line - 1 and self._fh.readline():
            self._line += 1

    def poll(self, max_messages: int, timeout_s: float = 0.0) -> list[Message]:
        """Read up to ``max_messages`` non-blank lines; sets ``exhausted`` at end of file."""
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
        """No-op: a file is replayed from a line number rather than committed."""
        return None  # files are replayed from a line number, not committed

    def close(self) -> None:
        """Close the file."""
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
        partition_factory: Callable[..., Any] = TopicPartition,
        offset_beginning: int = OFFSET_BEGINNING,
    ) -> None:
        """Subscribe ``consumer`` to ``topic``.

        ``partition_factory`` and ``offset_beginning`` default to confluent-kafka's
        ``TopicPartition`` and ``OFFSET_BEGINNING``; tests substitute fakes.
        """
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
        """Create a real consumer with auto-commit off and subscribe it."""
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
        """On partition assignment, rewind to the requested start position, if any."""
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
        """Fetch up to ``max_messages`` messages; broker-reported errors are logged and skipped."""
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
        """Synchronously commit, per partition, the offset after the highest one in ``messages``."""
        if not messages:
            return
        highest: dict[int, int] = {}
        for m in messages:
            highest[m.partition] = max(highest.get(m.partition, -1), m.offset)
        # Kafka commits the *next* offset to read.
        offsets = [self._tp(self._topic, p, o + 1) for p, o in sorted(highest.items())]
        self._consumer.commit(offsets=offsets, asynchronous=False)

    def close(self) -> None:
        """Leave the consumer group and close the consumer."""
        self._consumer.close()
