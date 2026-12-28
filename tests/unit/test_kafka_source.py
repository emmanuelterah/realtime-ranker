"""Tests for the Kafka source with a fake consumer."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from ranker.ingestion.sources import KafkaSource


@dataclass
class TP:
    """Fake TopicPartition."""

    topic: str
    partition: int
    offset: int = -1001


class FakeMsg:
    """Fake Kafka message."""

    def __init__(self, partition: int, offset: int, value: bytes, error: Any = None) -> None:
        """A message at ``partition``/``offset``, optionally carrying an error."""
        self._p, self._o, self._v, self._e = partition, offset, value, error

    def error(self) -> Any:
        """The error, if any."""
        return self._e

    def value(self) -> bytes:
        """The payload."""
        return self._v

    def topic(self) -> str:
        """Always ``events``."""
        return "events"

    def partition(self) -> int:
        """The partition."""
        return self._p

    def offset(self) -> int:
        """The offset."""
        return self._o


class FakeConsumer:
    """Fake consumer recording assignments and commits."""

    def __init__(self, batches: list[list[FakeMsg]]) -> None:
        """Serve ``batches`` in order from ``consume``."""
        self.batches = batches
        self.commits: list[list[TP]] = []
        self.assigned: list[TP] = []
        self.on_assign: Any = None
        self.closed = False
        self.assignment_now: list[TP] = []
        self.first_offset_after: dict[int, int] = {}
        self.asked_since: list[int] = []
        self.seeks: list[TP] = []

    def subscribe(self, topics: list[str], on_assign: Any = None) -> None:
        """Remember the assignment callback."""
        del topics
        self.on_assign = on_assign

    def assign(self, partitions: list[TP]) -> None:
        """Record an explicit assignment."""
        self.assigned = partitions

    def consume(self, num_messages: int, timeout: float) -> list[FakeMsg]:
        """Return the next canned batch, or nothing."""
        del num_messages, timeout
        return self.batches.pop(0) if self.batches else []

    def commit(self, offsets: list[TP], asynchronous: bool) -> None:
        """Record a synchronous commit."""
        assert asynchronous is False
        self.commits.append(offsets)

    def assignment(self) -> list[TP]:
        """The partitions currently assigned."""
        return self.assignment_now

    def offsets_for_times(self, partitions: list[TP], timeout: float) -> list[TP]:
        """The first offset at or after each requested time, -1 where there is none."""
        del timeout
        self.asked_since += [tp.offset for tp in partitions]
        return [
            TP(tp.topic, tp.partition, self.first_offset_after.get(tp.partition, -1))
            for tp in partitions
        ]

    def seek(self, partition: TP) -> None:
        """Record a seek."""
        self.seeks.append(partition)

    def close(self) -> None:
        """Mark closed."""
        self.closed = True


def test_commits_next_offset_per_partition() -> None:
    """Commit is the next offset to read, per partition."""
    consumer = FakeConsumer([[FakeMsg(0, 10, b"a"), FakeMsg(1, 5, b"b"), FakeMsg(0, 11, b"c")]])
    source = KafkaSource(consumer, "events", partition_factory=TP)
    messages = source.poll(10, 1.0)
    assert [m.source for m in messages] == [
        "kafka:events:0:10",
        "kafka:events:1:5",
        "kafka:events:0:11",
    ]
    source.commit(messages)
    assert consumer.commits == [[TP("events", 0, 12), TP("events", 1, 6)]]


def test_errors_are_skipped() -> None:
    """Broker errors are skipped, not delivered as messages."""
    consumer = FakeConsumer([[FakeMsg(0, 1, b"x", error="boom"), FakeMsg(0, 2, b"y")]])
    source = KafkaSource(consumer, "events", partition_factory=TP)
    assert [m.offset for m in source.poll(10, 1.0)] == [2]


def test_replay_from_beginning_rewinds_assigned_partitions() -> None:
    """--from-beginning rewinds every assigned partition."""
    consumer = FakeConsumer([])
    KafkaSource(consumer, "events", start="beginning", partition_factory=TP, offset_beginning=-2)
    partitions = [TP("events", 0), TP("events", 1)]
    consumer.on_assign(consumer, partitions)
    assert [p.offset for p in consumer.assigned] == [-2, -2]


def test_replay_from_offset() -> None:
    """--from-offset sets that offset on assignment."""
    consumer = FakeConsumer([])
    KafkaSource(consumer, "events", start=42, partition_factory=TP)
    consumer.on_assign(consumer, [TP("events", 0)])
    assert consumer.assigned[0].offset == 42


def test_resume_keeps_committed_offsets() -> None:
    """Without a start position, committed offsets are left alone and still assigned."""
    consumer = FakeConsumer([])
    KafkaSource(consumer, "events", partition_factory=TP)
    partitions = [TP("events", 0, 37)]
    consumer.on_assign(consumer, partitions)
    assert consumer.assigned == partitions
    assert consumer.assigned[0].offset == 37


def test_rewind_happens_once_per_partition() -> None:
    """A partition assigned again after a rebalance keeps its committed offset; a new one is
    rewound."""
    consumer = FakeConsumer([])
    KafkaSource(consumer, "events", start="beginning", partition_factory=TP, offset_beginning=-2)
    consumer.on_assign(consumer, [TP("events", 0)])
    assert [p.offset for p in consumer.assigned] == [-2]
    consumer.assigned = []
    consumer.on_assign(consumer, [TP("events", 0, 37)])
    assert [p.offset for p in consumer.assigned] == [37]
    consumer.on_assign(consumer, [TP("events", 0, 37), TP("events", 1)])
    assert [p.offset for p in consumer.assigned] == [37, -2]


def test_rewind_seeks_each_partition_to_its_first_message_of_the_window() -> None:
    """Rewind looks up the window's start per assigned partition and seeks those with messages."""
    consumer = FakeConsumer([])
    consumer.assignment_now = [TP("events", 0, 50), TP("events", 1, 70)]
    consumer.first_offset_after = {0: 40}
    source = KafkaSource(consumer, "events", partition_factory=TP)
    before = time.time()
    source.rewind(600)
    assert consumer.seeks == [TP("events", 0, 40)]
    assert all(abs(ms / 1000 - (before - 600)) < 5 for ms in consumer.asked_since)
