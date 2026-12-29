"""The feature writer on a Redis Cluster whose primaries fail and whose slots move.

``RANKER_REDIS_HA_IT`` names a node of a cluster with a replica per primary and
``--enable-debug-command yes`` (``make redis-cluster-ha``); the tests are skipped
without it. They put a primary to sleep until its replica takes over, and move slots
between primaries, so use a cluster kept for them.
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pytest
import redis.asyncio as aioredis

from helpers import assert_store_matches, impression, outcome
from ranker.ingestion.features import FeatureWriter
from ranker.ingestion.sources import FileSource
from ranker.ingestion.validate import Validator
from ranker.online.redis_store import RedisFeatureStore, connect
from ranker.online.store import MemoryFeatureStore

ENV = "RANKER_REDIS_HA_IT"
T0 = datetime(2026, 5, 1, tzinfo=UTC)
AS_OF = T0 + timedelta(days=11)
EVENTS = 40_000


@pytest.fixture(name="seed")
def fixture_seed() -> str:
    """The URL of a node of the cluster, skipping the test without one."""
    url = os.environ.get(ENV)
    if not url:
        pytest.skip(f"set {ENV}=redis://host:port/0 with `make redis-cluster-ha` running")
    return url


def _events() -> list[dict[str, Any]]:
    """Random positives and impressions of 400 users on 3,000 items over ten days."""
    rng = random.Random(11)
    events = []
    for n in range(EVENTS):
        user, item = f"u{rng.randrange(400)}", f"i{rng.randrange(3_000)}"
        ts = (T0 + timedelta(seconds=rng.randrange(10 * 86_400))).isoformat()
        kind = rng.choice(("impression", "view", "add_to_cart", "transaction"))
        if kind == "impression":
            events.append(impression(f"e{n}", user, item, ts, f"r{n}"))
        else:
            events.append(outcome(f"e{n}", kind, user, item, ts))
    return sorted(events, key=lambda e: (e["ts"], e["event_id"]))


class Node:
    """One cluster node as ``CLUSTER NODES`` lists it, with a client of its own."""

    def __init__(self, line: str) -> None:
        """Parse a ``CLUSTER NODES`` line."""
        fields = line.split()
        self.id = fields[0]
        host, port = fields[1].split("@")[0].rsplit(":", 1)
        self.host, self.port = host, int(port)
        self.primary = "master" in fields[2] and "fail" not in fields[2]
        self.failed = "fail" in fields[2]
        self.slots = [s for s in fields[8:] if not s.startswith("[")]
        self.client = aioredis.Redis(host=host, port=self.port)


async def _nodes(seed: str) -> list[Node]:
    """Every node of the cluster, as the seed node sees it."""
    url = urlparse(seed)
    admin = aioredis.Redis(host=url.hostname or "127.0.0.1", port=url.port or 6379)
    try:
        lines = (await admin.execute_command("CLUSTER", "NODES")).decode().splitlines()
    finally:
        await admin.aclose()
    return [Node(line) for line in lines if line.strip()]


async def _healthy(seed: str, timeout_s: float = 60.0) -> list[Node]:
    """Wait until every node is up and every primary has a replica; the nodes."""
    deadline = time.monotonic() + timeout_s
    while True:
        nodes = await _nodes(seed)
        primaries = [n for n in nodes if n.primary and n.slots]
        info = await nodes[0].client.execute_command("CLUSTER", "INFO")
        settled = b"cluster_state:ok" in info and not any(n.failed for n in nodes)
        if settled and len(nodes) >= 2 * len(primaries):
            return nodes
        if time.monotonic() > deadline:
            raise TimeoutError("the cluster did not recover")
        await asyncio.sleep(0.5)


async def _move_slots(nodes: list[Node], origin: Node, target: Node, slots: list[int]) -> None:
    """Migrate ``slots`` with their keys from ``origin`` to ``target``, as ``redis-cli`` does."""
    for slot in slots:
        await target.client.execute_command("CLUSTER", "SETSLOT", slot, "IMPORTING", origin.id)
        await origin.client.execute_command("CLUSTER", "SETSLOT", slot, "MIGRATING", target.id)
        while keys := await origin.client.execute_command("CLUSTER", "GETKEYSINSLOT", slot, 200):
            await origin.client.execute_command(
                "MIGRATE", target.host, target.port, "", 0, 5_000, "KEYS", *keys
            )
        for node in [n for n in nodes if n.primary]:
            await node.client.execute_command("CLUSTER", "SETSLOT", slot, "NODE", target.id)


async def _writer_run(
    seed: str, tmp_path: Path, fault: Any
) -> tuple[FeatureWriter, RedisFeatureStore, float]:
    """Write ``EVENTS`` events through the writer, starting ``fault`` once a third are
    applied; the writer, its store and the longest single store call in seconds."""
    events = _events()
    path = tmp_path / "events.jsonl"
    path.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")
    client = connect(seed, cluster=True, socket_timeout=1.0, socket_connect_timeout=1.0)
    store = RedisFeatureStore(
        client, prefix=f"ha-{uuid.uuid4().hex[:8]}", item_shards=64, timeout_s=1.0
    )
    writer = FeatureWriter(FileSource(path), store, Validator(), batch_size=200, heartbeat_s=1.0)
    slowest = 0.0
    apply_many = store.apply_many_applied

    async def timed(batch: Any) -> list[bool]:
        """Apply ``batch``, recording the longest call."""
        nonlocal slowest
        start = time.monotonic()
        try:
            return await apply_many(batch)
        finally:
            slowest = max(slowest, time.monotonic() - start)

    store.apply_many_applied = timed  # type: ignore[method-assign]
    task = asyncio.create_task(writer.run())
    while writer.stats.applied < EVENTS // 3 and not task.done():
        await asyncio.sleep(0.05)
    await fault()
    await task
    memory = MemoryFeatureStore(T0)
    validator = Validator()
    memory.apply_all(validator.parse(json.dumps(e).encode()).model_dump() for e in events)  # type: ignore[union-attr]
    users = sorted({e["user_id"] for e in events})
    items = sorted({e["item_id"] for e in events})
    await assert_store_matches(store, memory, users, items, AS_OF)
    return writer, store, slowest


@pytest.mark.asyncio
async def test_the_writer_rides_out_a_failover_and_replays_what_was_lost(
    seed: str, tmp_path: Path
) -> None:
    """A primary that stops answering is replaced by its replica; the writer retries,
    sees the new primary, replays the stream, and the store matches the memory store."""
    nodes = await _healthy(seed)
    victim = next(n for n in nodes if n.primary and n.slots)

    sleeps: list[asyncio.Task[Any]] = []

    async def fault() -> None:
        """Put the primary to sleep for longer than the node timeout, in the background."""
        sleeps.append(asyncio.create_task(victim.client.execute_command("DEBUG", "SLEEP", 6)))

    writer, store, slowest = await _writer_run(seed, tmp_path, fault)
    await asyncio.gather(*sleeps, return_exceptions=True)
    try:
        print(f"\nfailover: {writer.stats}, slowest write {slowest:.2f} s")
        assert writer.stats.rewinds >= 1
        assert writer.stats.received >= EVENTS
        assert slowest < 10.0
    finally:
        await store.close()
        await _healthy(seed)


@pytest.mark.asyncio
async def test_the_writer_keeps_writing_while_slots_move(seed: str, tmp_path: Path) -> None:
    """Slots migrating between primaries mid-write redirect the writer's scripts; no
    replay is needed and the store matches the memory store. The slots move back after."""
    nodes = await _healthy(seed)
    primaries = [n for n in nodes if n.primary and n.slots]
    src, dst = primaries[0], primaries[1]
    first = int(src.slots[0].split("-")[0])
    slots = list(range(first, first + 400))

    async def fault() -> None:
        """Move 400 slots from one primary to another."""
        await _move_slots(nodes, src, dst, slots)

    writer, store, slowest = await _writer_run(seed, tmp_path, fault)
    try:
        print(f"\nslot move: {writer.stats}, slowest write {slowest:.2f} s")
        assert writer.stats.rewinds == 0
        assert writer.stats.received >= EVENTS
    finally:
        await store.close()
        await _move_slots(nodes, origin=dst, target=src, slots=slots)
