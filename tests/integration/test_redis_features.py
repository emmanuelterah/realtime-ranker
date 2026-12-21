"""Redis online store against real servers: ``RANKER_REDIS_IT`` names a single Redis and
``RANKER_REDIS_CLUSTER_IT`` a node of a Redis Cluster; tests for an unset one are skipped."""

from __future__ import annotations

import os
import random
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np
import pytest
import redis.asyncio as aioredis
import redis.exceptions

from ranker.online.redis_store import RedisFeatureStore, StoreLayoutError, connect
from ranker.online.store import MemoryFeatureStore
from ranker.ranking.features import Codes, RequestFeatures, feature_matrix

TARGETS = {"single": "RANKER_REDIS_IT", "cluster": "RANKER_REDIS_CLUSTER_IT"}

T0 = datetime(2026, 5, 1, tzinfo=UTC)
AS_OF = T0 + timedelta(days=11)


def _events() -> list[dict]:
    """Random positives and impressions over ten days, oldest first."""
    rng = random.Random(3)
    kinds = ("impression", "view", "add_to_cart", "transaction")
    events = [
        {
            "event_id": f"e{n}",
            "event_type": rng.choice(kinds),
            "user_id": f"u{rng.randrange(5)}",
            "item_id": f"i{rng.randrange(12)}",
            "ts": T0 + timedelta(seconds=rng.randrange(10 * 86_400)),
            "surface": "home_feed",
            "context": {"locale": rng.choice(["en-US", "de-DE"])},
        }
        for n in range(300)
    ]
    return sorted(events, key=lambda e: (e["ts"], e["event_id"]))


@pytest.fixture(name="target", params=sorted(TARGETS))
def fixture_target(request: pytest.FixtureRequest) -> str:
    """``single`` or ``cluster``, skipped unless its environment variable names a server."""
    if not os.environ.get(TARGETS[request.param]):
        pytest.skip(f"set {TARGETS[request.param]}=redis://host:port/db with Redis running")
    return str(request.param)


def _client(target: str) -> Any:
    """A client for ``target``."""
    return connect(os.environ[TARGETS[target]], cluster=target == "cluster")


async def _store(target: str = "single", prefix: str = "") -> RedisFeatureStore:
    """A store on ``target`` under ``prefix`` (default: a fresh one) with its reference set
    to ``T0``."""
    store = RedisFeatureStore(
        _client(target), prefix=prefix or f"test-{uuid.uuid4().hex[:8]}", timeout_s=1.0
    )
    await store.init_ref(T0)
    return store


def _rows(view, history: tuple[str, ...]) -> np.ndarray:  # type: ignore[no-untyped-def]
    """Feature rows for every item, for user u1."""
    request = RequestFeatures("u1", "home_feed", "en-US", "ios", AS_OF, history)
    return feature_matrix(view, Codes(), {}, request, [(f"i{n}", 0.5, n + 1) for n in range(13)])


@pytest.mark.asyncio
async def test_redis_matches_memory_whatever_the_order(target: str) -> None:
    """Shuffled writes to Redis give the features and histories of in-order memory writes."""
    events = _events()
    memory = MemoryFeatureStore(T0)
    memory.apply_all(events)
    store = await _store(target)
    shuffled = list(events)
    random.Random(7).shuffle(shuffled)
    try:
        assert await store.apply_many(shuffled) == len(events)
        assert await store.apply_many(shuffled[:40]) == 0
        assert await store.freshness() == (memory.newest, None)
        await store.heartbeat(1_700_000_000.5)
        assert await store.freshness() == (memory.newest, 1_700_000_000.5)
        state = await store.state(AS_OF)
        for n in range(5):
            assert await store.user(f"u{n}") == memory.user(f"u{n}")
        history = memory.user("u1").history  # type: ignore[union-attr]
        view = memory.state(AS_OF)
        state.user_total, state.user_last = view.user_total, view.user_last
        np.testing.assert_allclose(_rows(state, history), _rows(view, history), rtol=1e-9)
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_reference_is_set_once(target: str) -> None:
    """A second writer keeps the first writer's reference instant."""
    store = await _store(target)
    try:
        assert await store.init_ref(T0 + timedelta(days=5)) == T0.timestamp()
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_a_full_store_refuses_writes_and_a_replay_converges(target: str) -> None:
    """Under noeviction a full Redis refuses writes; replaying everything once memory is
    raised applies only the refused events and yields the features of a clean write."""
    if target == "cluster":
        pytest.skip("sets maxmemory on one server")
    events = _events()
    memory = MemoryFeatureStore(T0)
    memory.apply_all(events)
    store = await _store()
    admin = aioredis.from_url(os.environ["RANKER_REDIS_IT"])
    saved = await admin.config_get("maxmemory*")
    try:
        await admin.config_set("maxmemory-policy", "noeviction")
        assert await store.apply_many(events[:120]) == 120
        used, _ = await store.memory_use()
        await admin.config_set("maxmemory", str(used - 1))
        with pytest.raises(redis.exceptions.ResponseError, match="maxmemory"):
            await store.apply_many(events)
        assert (await store.memory_use())[1] == used - 1
        await admin.config_set("maxmemory", "0")
        assert await store.apply_many(events) == len(events) - 120
        for n in range(5):
            assert await store.user(f"u{n}") == memory.user(f"u{n}")
        history = memory.user("u1").history  # type: ignore[union-attr]
        state, view = await store.state(AS_OF), memory.state(AS_OF)
        state.user_total, state.user_last = view.user_total, view.user_last
        np.testing.assert_allclose(_rows(state, history), _rows(view, history), rtol=1e-9)
    finally:
        await admin.config_set("maxmemory", saved["maxmemory"])
        await admin.config_set("maxmemory-policy", saved["maxmemory-policy"])
        await admin.aclose()
        await store.close()


@pytest.mark.asyncio
async def test_lost_scripts_are_reloaded(target: str) -> None:
    """After the servers forget their scripts, as on a restart, a write loads them again."""
    events = _events()
    store = await _store(target)
    try:
        assert await store.apply_many(events[:50]) == 50
        admin = _client(target)
        await admin.script_flush()
        await admin.aclose()
        assert await store.apply_many(events) == len(events) - 50
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_a_store_of_the_older_layout_is_refused(target: str) -> None:
    """A store with a reference instant but no shard count cannot be read or written."""
    client = _client(target)
    prefix = f"test-{uuid.uuid4().hex[:8]}"
    await client.set(f"{prefix}:ref", "0.0")
    store = RedisFeatureStore(client, prefix=prefix, timeout_s=1.0)
    try:
        with pytest.raises(StoreLayoutError):
            await store.load_ref()
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_item_shards_spread_over_the_cluster() -> None:
    """With the default item shards, every primary of a three-node cluster holds item keys."""
    if not os.environ.get(TARGETS["cluster"]):
        pytest.skip("set RANKER_REDIS_CLUSTER_IT=redis://host:port/0 with a cluster running")
    prefix = f"test-{uuid.uuid4().hex[:8]}"
    store = await _store("cluster", prefix)
    client = _client("cluster")
    try:
        await store.apply_many(_events())
        await client.initialize()
        holders = []
        for node in client.get_primaries():
            keys = await client.keys(f"{prefix}:{{i*", target_nodes=node)
            holders.append(len(keys))
        assert len(holders) >= 3 and all(holders), holders
    finally:
        await client.aclose()
        await store.close()
