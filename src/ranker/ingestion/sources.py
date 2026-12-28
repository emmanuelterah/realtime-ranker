"""Message sources: JSONL files and Kafka."""

from __future__ import annotations

import time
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
    source: str
    partition: int = 0
    offset: int = 0


class Source(Protocol):
    """A stream of raw messages with explicit, post-write commits."""

    exhausted: bool

    def poll(self, max_messages: int, timeout_s: float) -> list[Message]:
        """Return up to ``max_messages`` messages, waiting at most ``timeout_s``."""

    def commit(self, messages: list[Message]) -> None:
        """Acknowledge messages that have been durably written."""

    def rewind(self, seconds: float) -> None:
        """Deliver again the messages of the last ``seconds``, or more."""

    def close(self) -> None:
        """Release the underlying file or connection."""


class FileSource:
    """JSON lines from a file. Position = line number (1-based)."""

    def __init__(self, path: Path, start_line: int = 1) -> None:
        """Open ``path`` and skip to ``start_line`` (1-based)."""
        self._path = path
        self._start_line = start_line
        self._fh = path.open("rb")
        self._line = 0
        self.exhausted = False
        self._skip()

    def _skip(self) -> None:
        """Read past the lines before the start line."""
        while self._line < self._start_line - 1 and self._fh.readline():
            self._line += 1

    def poll(self, max_messages: int, timeout_s: float = 0.0) -> list[Message]:
        """Read up to ``max_messages`` non-blank lines; set ``exhausted`` at EOF."""
        del timeout_s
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
        """No-op."""
        del messages

    def rewind(self, seconds: float) -> None:
        """Start again from the start line; lines carry no time to go back by."""
        del seconds
        self._fh.seek(0)
        self._line = 0
        self.exhausted = False
        self._skip()

    def close(self) -> None:
        """Close the file."""
        self._fh.close()


class KafkaSource:
    """Kafka consumer with manual commits and an optional rewind of each partition the first
    time it is assigned."""

    def __init__(
        self,
        consumer: Any,
        topic: str,
        start: str | int | None = None,
        partition_factory: Callable[..., Any] = TopicPartition,
        offset_beginning: int = OFFSET_BEGINNING,
    ) -> None:
        """Subscribe to ``topic``; ``start`` is ``"beginning"``, an offset, or ``None``."""
        self._consumer = consumer
        self._topic = topic
        self._start = start
        self._tp = partition_factory
        self._offset_beginning = offset_beginning
        self._rewound: set[int] = set()
        self.exhausted = False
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
        """Rewind partitions assigned for the first time to the requested start position, if
        any; a partition assigned again after a rebalance resumes from its committed offset."""
        fresh = [tp for tp in partitions if tp.partition not in self._rewound]
        if self._start is not None and fresh:
            offset = self._offset_beginning if self._start == "beginning" else int(self._start)
            for tp in fresh:
                tp.offset = offset
                self._rewound.add(tp.partition)
            get_logger().info(
                "kafka partitions rewound",
                extra={"fields": {"topic": self._topic, "offset": self._start, "n": len(fresh)}},
            )
        consumer.assign(partitions)

    def poll(self, max_messages: int, timeout_s: float) -> list[Message]:
        """Fetch up to ``max_messages`` messages, skipping errors."""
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
        """Synchronously commit the next offset per partition."""
        if not messages:
            return
        highest: dict[int, int] = {}
        for m in messages:
            highest[m.partition] = max(highest.get(m.partition, -1), m.offset)
        offsets = [self._tp(self._topic, p, o + 1) for p, o in sorted(highest.items())]
        self._consumer.commit(offsets=offsets, asynchronous=False)

    def rewind(self, seconds: float) -> None:
        """Move each assigned partition back to its first message of the last ``seconds``;
        a partition with no message since then stays where it is."""
        since_ms = int((time.time() - seconds) * 1000)
        wanted = [self._tp(tp.topic, tp.partition, since_ms) for tp in self._consumer.assignment()]
        moved = 0
        for tp in self._consumer.offsets_for_times(wanted, timeout=10.0) if wanted else []:
            if tp.offset >= 0:
                self._consumer.seek(tp)
                moved += 1
        get_logger().warning(
            "kafka partitions rewound",
            extra={"fields": {"topic": self._topic, "seconds": seconds, "n": moved}},
        )

    def close(self) -> None:
        """Leave the consumer group and close the consumer."""
        self._consumer.close()
