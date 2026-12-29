"""Feature writer: keeps the online feature store current from the event stream.

python -m ranker.ingestion.features --redis-url redis://localhost:6379/0 --bootstrap file
python -m ranker.ingestion.features --redis-url redis://localhost:6379/0 kafka
python -m ranker.ingestion.features --bootstrap-bucket logs/events/ kafka

A store with no reference instant is empty. Only then does the writer fill it:
``--bootstrap`` loads every event in the latest snapshot, ``--bootstrap-bucket`` every
event file the ingester shipped under that bucket prefix (with ``--compacted``, the
compacted copy plus the files shipped since), and on Kafka it then replays
the topic from its oldest retained event, ignoring the group's offsets. Events seen in
both are dropped by the store's dedupe. A store that is not empty is never filled
again, because events whose markers have expired would be counted twice.
With ``--metrics-port`` the writer serves Prometheus metrics, including outcome counts
of the impressions it sees on the stream (``ranker.ingestion.outcome_tracker``).
"""

from __future__ import annotations

import argparse
import asyncio
import math
import tempfile
import time
from collections.abc import Awaitable, Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

import duckdb
from prometheus_client import start_http_server
from redis.exceptions import (
    ClusterDownError,
    MasterDownError,
    ReadOnlyError,
    TryAgainError,
)
from redis.exceptions import (
    ConnectionError as RedisConnectionError,
)
from redis.exceptions import (
    TimeoutError as RedisTimeoutError,
)

from ranker.common.config import Settings
from ranker.common.logging import configure_logging, get_logger
from ranker.common.metrics import (
    FEATURE_STORE_MAXMEMORY,
    FEATURE_STORE_MEMORY,
    WRITER_EVENTS,
    WRITER_RETRIES,
    WRITER_REWINDS,
)
from ranker.ingestion.outcome_tracker import OutcomeTracker
from ranker.ingestion.sources import FileSource, KafkaSource, Source
from ranker.ingestion.validate import Rejection, Validator
from ranker.offline.snapshot import resolve_snapshot, verify_snapshot
from ranker.online.redis_store import RedisFeatureStore, connect
from ranker.sync.bucket import Bucket, SyncSettings
from ranker.sync.compacted import latest
from ranker.sync.ship import pull

BATCH = 2_000


T = TypeVar("T")
# Errors a failover or a slot migration can cause; a retry of the same call can succeed.
TRANSIENT = (
    RedisConnectionError,
    RedisTimeoutError,
    ClusterDownError,
    TryAgainError,
    MasterDownError,
    ReadOnlyError,
)


@dataclass(frozen=True)
class Recovery:
    """How the writer gets through store failures."""

    # Seconds to keep retrying a call that fails on a connection or cluster error.
    retry_s: float = 120.0
    # Seconds of stream to replay when a primary of the store is replaced.
    rewind_s: float = 900.0


@dataclass
class WriterStats:
    """Counters for one writer run."""

    received: int = 0
    applied: int = 0
    duplicates: int = 0
    rejected: int = 0
    retries: int = 0
    rewinds: int = 0


def snapshot_events(snapshot_dir: Path, batch: int = BATCH) -> Iterator[list[dict[str, Any]]]:
    """Every event in a verified snapshot, oldest first, in batches."""
    verify_snapshot(snapshot_dir)
    return parquet_events(str(snapshot_dir / "events.parquet"), batch)


def parquet_events(source: str | list[str], batch: int = BATCH) -> Iterator[list[dict[str, Any]]]:
    """Every distinct event in the Parquet files matching ``source``, paths or globs of
    snapshot, offline-store or compacted files, oldest first, in batches."""
    sources = [source] if isinstance(source, str) else source
    listed = ", ".join(f"'{s}'" for s in sources)
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    cursor = con.execute(
        f"""
        SELECT DISTINCT ON (event_id)
            event_id, event_type, user_id, item_id, ts, surface, locale, device
        FROM read_parquet([{listed}], union_by_name = true)
        ORDER BY ts, event_id
        """
    )
    while rows := cursor.fetchmany(batch):
        yield [
            {
                "event_id": r[0],
                "event_type": r[1],
                "user_id": r[2],
                "item_id": r[3],
                "ts": r[4],
                "surface": r[5],
                "context": {k: v for k, v in (("locale", r[6]), ("device", r[7])) if v},
            }
            for r in rows
        ]


def bootstrap_decision(store_empty: bool, state: str | None) -> str:
    """What to do with a requested bootstrap: ``"fresh"`` for an empty store with no
    marker, ``"resume"`` after a crash left the marker running, and ``"skip"`` when a
    bootstrap already finished or a non-empty legacy store has no marker."""
    if state == "running":
        return "resume"
    if state == "done":
        return "skip"
    return "fresh" if store_empty else "skip"


async def bootstrap(
    store: RedisFeatureStore, batches: Iterable[list[dict[str, Any]]]
) -> WriterStats:
    """Load event batches into the store, setting its reference instant from the first
    event. The bootstrap marker stays ``"running"`` until every batch is applied, so a
    crash mid-fill resumes with the store's dedupe instead of skipping the fill."""
    await store.set_bootstrap_state("running")
    stats = WriterStats()
    for events in batches:
        if store.ref is None:
            await store.init_ref(events[0]["ts"])
        applied = await store.apply_many(events)
        stats.received += len(events)
        stats.applied += applied
        stats.duplicates += len(events) - applied
    await store.set_bootstrap_state("done")
    return stats


class FeatureWriter:
    """Moves validated events from a source into the online store, committing after each
    batch. Retries store calls through connection and cluster errors, and replays the
    recent stream when a primary of the store is replaced."""

    def __init__(
        self,
        source: Source,
        store: RedisFeatureStore,
        validator: Validator,
        *,
        batch_size: int = BATCH,
        poll_timeout_s: float = 1.0,
        heartbeat_s: float = 10.0,
        tracker: OutcomeTracker | None = None,
        recovery: Recovery = Recovery(),
    ) -> None:
        """Write batches of up to ``batch_size`` messages; record a heartbeat in the store at
        most every ``heartbeat_s`` seconds, whether or not messages arrive; pass valid
        events to ``tracker`` if given; retry and replay as ``recovery`` says."""
        self._source = source
        self._store = store
        self._validator = validator
        self._batch_size = batch_size
        self._poll_timeout = poll_timeout_s
        self._heartbeat_s = heartbeat_s
        self._beat_at = -math.inf
        self._tracker = tracker
        self._recovery = recovery
        self._primaries: frozenset[str] | None = None
        self._suspect = False
        self.stats = WriterStats()

    async def run(self, *, idle_timeout_s: float | None = None) -> WriterStats:
        """Consume until the source is exhausted or idle for ``idle_timeout_s``."""
        last_message = time.monotonic()
        try:
            while True:
                messages = await asyncio.to_thread(
                    self._source.poll, self._batch_size, self._poll_timeout
                )
                if messages:
                    last_message = time.monotonic()
                    await self._write(messages)
                    self._source.commit(messages)
                await self._beat()
                quiet_s = time.monotonic() - last_message
                idle = idle_timeout_s is not None and quiet_s >= idle_timeout_s
                if self._source.exhausted or idle:
                    break
        finally:
            self._source.close()
        get_logger().info("feature writer finished", extra={"fields": self.stats.__dict__})
        return self.stats

    async def _beat(self) -> None:
        """Write a heartbeat, read the store's memory use and check its primaries if
        ``heartbeat_s`` has passed since the last time, or a store call failed since."""
        if self._suspect or time.monotonic() - self._beat_at >= self._heartbeat_s:
            self._suspect = False
            await self._call("heartbeat", lambda: self._store.heartbeat(time.time()))
            used, limit = await self._call("memory", self._store.memory_use)
            FEATURE_STORE_MEMORY.set(used)
            FEATURE_STORE_MAXMEMORY.set(limit)
            await self._check_primaries()
            self._beat_at = time.monotonic()

    async def _check_primaries(self) -> None:
        """Replay the last ``rewind_s`` of the stream if a primary has a replication ID it
        did not have at the last check: it took over, or restarted, and may lack writes the
        old one acknowledged."""
        current = await self._call("primaries", self._store.primaries)
        if self._primaries is not None and current - self._primaries:
            self.stats.rewinds += 1
            WRITER_REWINDS.inc()
            get_logger().warning(
                "a feature store primary was replaced; replaying the recent stream",
                extra={"fields": {"rewind_s": self._recovery.rewind_s}},
            )
            self._source.rewind(self._recovery.rewind_s)
        self._primaries = current

    async def _call(self, op: str, factory: Callable[[], Awaitable[T]]) -> T:
        """Await ``factory()``, retrying connection and cluster errors with backoff for up
        to ``retry_s`` before raising the last one."""
        deadline = time.monotonic() + self._recovery.retry_s
        delay = 0.1
        while True:
            try:
                return await factory()
            except TRANSIENT as exc:
                if time.monotonic() + delay > deadline:
                    raise
                self._suspect = True
                self.stats.retries += 1
                WRITER_RETRIES.inc()
                get_logger().warning(
                    "feature store call failed; retrying",
                    extra={"fields": {"op": op, "error": repr(exc), "delay_s": delay}},
                )
                await asyncio.sleep(delay)
                delay = min(delay * 2, 5.0)

    async def _write(self, messages: list[Any]) -> None:
        """Validate a batch and apply the valid events."""
        events = []
        for message in messages:
            result = self._validator.parse(message.value)
            if isinstance(result, Rejection):
                self.stats.rejected += 1
                WRITER_EVENTS.labels("rejected").inc()
                continue
            events.append(result.model_dump())
        self.stats.received += len(messages)
        if not events:
            return
        if self._store.ref is None:
            first = min(e["ts"] for e in events)
            await self._call("init", lambda: self._store.init_ref(first))
        applied_flags = await self._apply(events)
        applied = sum(applied_flags)
        self.stats.applied += applied
        self.stats.duplicates += len(events) - applied
        WRITER_EVENTS.labels("applied").inc(applied)
        WRITER_EVENTS.labels("duplicate").inc(len(events) - applied)
        self._track([event for event, new in zip(events, applied_flags, strict=True) if new])

    async def _apply(self, events: list[dict[str, Any]]) -> list[bool]:
        """Apply ``events`` and return whether each was newly applied. Stores without
        ``apply_many_applied`` are applied one event at a time so duplicates in a batch
        still yield exact per-event flags."""
        applied_many = getattr(self._store, "apply_many_applied", None)
        if callable(applied_many):
            return await self._call("write", lambda: applied_many(events))
        flags: list[bool] = []
        for event in events:
            batch = [event]

            async def apply_one(batch: list[dict[str, Any]] = batch) -> int:
                """Apply this event alone."""
                return await self._store.apply_many(batch)

            count = await self._call("write", apply_one)
            flags.append(count == 1)
        return flags

    def _track(self, events: list[dict[str, Any]]) -> None:
        """Pass events to the outcome tracker; a tracker error never stops the writer."""
        if self._tracker is None:
            return
        try:
            self._tracker.observe_many(events)
        except Exception:  # pylint: disable=broad-exception-caught
            get_logger().exception("outcome tracking failed; features are unaffected")


def build_parser(cfg: Settings) -> argparse.ArgumentParser:
    """Argument parser with ``file`` and ``kafka`` subcommands."""
    parser = argparse.ArgumentParser(prog="python -m ranker.ingestion.features")
    parser.add_argument("--redis-url", default=cfg.features_redis_url or "redis://localhost:6379/0")
    parser.add_argument("--prefix", default=cfg.features_prefix)
    parser.add_argument("--history-len", type=int, default=cfg.retrieval_history_len)
    parser.add_argument("--dedupe-ttl", type=int, default=cfg.features_dedupe_ttl_s)
    parser.add_argument("--cluster", action="store_true", default=cfg.features_redis_cluster)
    parser.add_argument("--item-shards", type=int, default=cfg.features_item_shards)
    parser.add_argument("--write-timeout-s", type=float, default=cfg.features_write_timeout_s)
    parser.add_argument("--retry-s", type=float, default=cfg.features_retry_s)
    parser.add_argument("--rewind-s", type=float, default=cfg.features_rewind_s)
    filling = parser.add_mutually_exclusive_group()
    filling.add_argument(
        "--bootstrap", action="store_true", help="fill an empty store from the latest snapshot"
    )
    filling.add_argument(
        "--bootstrap-bucket",
        default=None,
        metavar="PREFIX",
        help="fill an empty store from the event files under this bucket prefix",
    )
    parser.add_argument(
        "--compacted",
        default=None,
        metavar="PREFIX",
        help="with --bootstrap-bucket, start from the compacted copy under this prefix",
    )
    parser.add_argument("--root", type=Path, default=cfg.offline_root)
    parser.add_argument("--snapshot", default=None)
    parser.add_argument("--metrics-port", type=int, default=cfg.features_metrics_port)
    parser.add_argument("--click-window", type=float, default=cfg.outcome_click_window_s)
    parser.add_argument("--conversion-window", type=float, default=cfg.outcome_conversion_window_s)
    parser.add_argument("--max-tracked", type=int, default=cfg.outcome_max_tracked)
    sub = parser.add_subparsers(dest="mode", required=True)
    f = sub.add_parser("file", help="read a JSONL file")
    f.add_argument("--input", type=Path, default=Path("data/events.jsonl"))
    k = sub.add_parser("kafka", help="consume from Kafka/Redpanda")
    k.add_argument("--bootstrap-servers", default=cfg.kafka_bootstrap)
    k.add_argument("--topic", default=cfg.kafka_topic)
    k.add_argument("--group", default="ranker-features")
    k.add_argument("--from-beginning", action="store_true")
    k.add_argument("--idle-timeout", type=float, default=None)
    return parser


def kafka_start(
    *, from_beginning: bool, store_empty: bool, bootstrap_resuming: bool = False
) -> str | None:
    """``"beginning"`` when the topic must be replayed: asked for, the store was empty, or a
    bootstrap is resuming after a crash; ``None`` to resume from the group's committed
    offsets."""
    if from_beginning or store_empty or bootstrap_resuming:
        return "beginning"
    return None


def bucket_events(
    bucket: Bucket, prefix: str, scratch: Path, compacted: str | None = None
) -> Iterator[list[dict[str, Any]]]:
    """Every event in the Parquet files under ``prefix`` in ``bucket``, downloaded to
    ``scratch``, oldest first, in batches; none if there are no files. With a compaction
    under ``compacted``, its file plus the event files it may not cover."""
    sources: list[str] = []
    since = None
    copy = latest(bucket, compacted) if compacted else None
    if copy is not None:
        bucket.download_from(copy.key, scratch / "compacted.parquet")
        sources.append(str(scratch / "compacted.parquet"))
        since = copy.since()
    pulled = pull(bucket, prefix, scratch / "events", since)
    get_logger().info(
        "event files pulled for bootstrap",
        extra={"fields": {"prefix": prefix, "files": pulled, "compacted": copy is not None}},
    )
    if pulled:
        sources.append(str(scratch / "events" / "**" / "*.parquet"))
    return parquet_events(sources) if sources else iter(())


async def fill(store: RedisFeatureStore, args: argparse.Namespace) -> WriterStats | None:
    """Bootstrap an empty store from the snapshot or the bucket, as asked; ``None`` if no
    bootstrap was asked for."""
    if args.bootstrap:
        return await bootstrap(store, snapshot_events(resolve_snapshot(args.root, args.snapshot)))
    if args.bootstrap_bucket:
        with tempfile.TemporaryDirectory(prefix="bootstrap-") as scratch:
            bucket = Bucket.from_settings(SyncSettings())
            batches = bucket_events(bucket, args.bootstrap_bucket, Path(scratch), args.compacted)
            return await bootstrap(store, batches)
    return None


async def run(args: argparse.Namespace) -> WriterStats:
    """Bootstrap if asked, then write the stream."""
    client = connect(
        args.redis_url,
        cluster=args.cluster,
        socket_timeout=args.write_timeout_s,
        socket_connect_timeout=args.write_timeout_s,
    )
    store = RedisFeatureStore(
        client,
        prefix=args.prefix,
        history_len=args.history_len,
        dedupe_ttl_s=args.dedupe_ttl,
        item_shards=args.item_shards,
    )
    try:
        store_empty = await store.load_ref() is None
        decision = bootstrap_decision(store_empty, await store.bootstrap_state())
        resuming = decision == "resume"
        loaded = await fill(store, args) if decision != "skip" else None
        if loaded is not None:
            print(f"bootstrap: {loaded.applied} applied, {loaded.duplicates} already present")
        elif args.bootstrap or args.bootstrap_bucket:
            print("bootstrap skipped: the store is already bootstrapped or not empty")
        source: Source
        if args.mode == "file":
            source = FileSource(args.input)
        else:
            start = kafka_start(
                from_beginning=args.from_beginning,
                store_empty=store_empty,
                bootstrap_resuming=resuming,
            )
            if start and not args.from_beginning:
                get_logger().info("feature store is empty; replaying the topic from the start")
            source = KafkaSource.connect(args.bootstrap_servers, args.topic, args.group, start)
        idle = getattr(args, "idle_timeout", None)
        tracker = OutcomeTracker(
            args.click_window, args.conversion_window, max_tracked=args.max_tracked
        )
        writer = FeatureWriter(
            source,
            store,
            Validator(),
            tracker=tracker,
            recovery=Recovery(retry_s=args.retry_s, rewind_s=args.rewind_s),
        )
        return await writer.run(idle_timeout_s=idle)
    finally:
        await client.aclose()


def main() -> None:
    """CLI entry point."""
    cfg = Settings()
    args = build_parser(cfg).parse_args()
    configure_logging(cfg.log_level)
    if args.metrics_port:
        start_http_server(args.metrics_port)
    stats = asyncio.run(run(args))
    print(
        f"stream: {stats.applied} applied, {stats.duplicates} duplicates, "
        f"{stats.rejected} rejected of {stats.received}"
    )


if __name__ == "__main__":
    main()
