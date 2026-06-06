from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ranker.ingestion.sources import KafkaSource


@dataclass
class TP:
    topic: str
    partition: int
    offset: int = -1001


class FakeMsg:
    def __init__(self, partition: int, offset: int, value: bytes, error: Any = None) -> None:
        self._p, self._o, self._v, self._e = partition, offset, value, error

    def error(self) -> Any:
        return self._e

    def value(self) -> bytes:
        return self._v

    def topic(self) -> str:
        return "events"

    def partition(self) -> int:
        return self._p

    def offset(self) -> int:
        return self._o


class FakeConsumer:
    def __init__(self, batches: list[list[FakeMsg]]) -> None:
        self.batches = batches
        self.commits: list[list[TP]] = []
        self.assigned: list[TP] = []
        self.on_assign: Any = None
        self.closed = False

    def subscribe(self, topics: list[str], on_assign: Any = None) -> None:
        self.on_assign = on_assign

    def assign(self, partitions: list[TP]) -> None:
        self.assigned = partitions

    def consume(self, num_messages: int, timeout: float) -> list[FakeMsg]:
        return self.batches.pop(0) if self.batches else []

    def commit(self, offsets: list[TP], asynchronous: bool) -> None:
        assert asynchronous is False
        self.commits.append(offsets)

    def close(self) -> None:
        self.closed = True


def test_commits_next_offset_per_partition() -> None:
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
    consumer = FakeConsumer([[FakeMsg(0, 1, b"x", error="boom"), FakeMsg(0, 2, b"y")]])
    source = KafkaSource(consumer, "events", partition_factory=TP)
    assert [m.offset for m in source.poll(10, 1.0)] == [2]


def test_replay_from_beginning_rewinds_assigned_partitions() -> None:
    consumer = FakeConsumer([])
    KafkaSource(consumer, "events", start="beginning", partition_factory=TP, offset_beginning=-2)
    partitions = [TP("events", 0), TP("events", 1)]
    consumer.on_assign(consumer, partitions)
    assert [p.offset for p in consumer.assigned] == [-2, -2]


def test_replay_from_offset() -> None:
    consumer = FakeConsumer([])
    KafkaSource(consumer, "events", start=42, partition_factory=TP)
    consumer.on_assign(consumer, [TP("events", 0)])
    assert consumer.assigned[0].offset == 42


def test_resume_keeps_committed_offsets() -> None:
    consumer = FakeConsumer([])
    KafkaSource(consumer, "events", partition_factory=TP)
    consumer.on_assign(consumer, [TP("events", 0)])
    assert consumer.assigned == []
