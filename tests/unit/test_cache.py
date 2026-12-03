"""Tests for the result caches and the circuit breaker."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from ranker.common.breaker import BreakerState, CircuitBreaker
from ranker.serving.cache import MemoryCache, RedisCache


class FakeClock:
    """A manually advanced clock for breaker tests."""

    def __init__(self) -> None:
        """Start at time zero."""
        self.now = 0.0

    def __call__(self) -> float:
        """Return the current fake time."""
        return self.now


class FakeRedis:
    """In-memory async Redis that can be set down or slow."""

    def __init__(self) -> None:
        """Start empty, healthy, with no calls recorded."""
        self.data: dict[str, str] = {}
        self.down = False
        self.slow = False
        self.calls = 0

    async def _maybe_fail(self) -> None:
        """Count the call, then fail or stall if configured to."""
        self.calls += 1
        if self.down:
            raise ConnectionError("redis down")
        if self.slow:
            await asyncio.sleep(1.0)

    async def get(self, key: str) -> Any:
        """Async GET."""
        await self._maybe_fail()
        return self.data.get(key)

    async def setex(self, key: str, ttl: int, value: str) -> None:
        """Async SETEX (TTL ignored)."""
        del ttl
        await self._maybe_fail()
        self.data[key] = value

    async def aclose(self) -> None:
        """No-op."""
        return None


def test_breaker_opens_after_threshold_and_recovers() -> None:
    """Closed, open after N failures, one half-open probe, then closed."""
    clock = FakeClock()
    breaker = CircuitBreaker(failure_threshold=3, reset_after_s=10, clock=clock)
    for _ in range(3):
        assert breaker.allow()
        breaker.record_failure()
    assert breaker.state is BreakerState.OPEN
    assert not breaker.allow()

    clock.now = 10.5
    assert breaker.allow()
    assert breaker.state is BreakerState.HALF_OPEN
    assert not breaker.allow()
    breaker.record_success()
    assert breaker.state is BreakerState.CLOSED


def test_failed_probe_reopens() -> None:
    """A failed half-open probe re-opens the breaker for another full period."""
    clock = FakeClock()
    breaker = CircuitBreaker(failure_threshold=1, reset_after_s=5, clock=clock)
    breaker.record_failure()
    clock.now = 6
    assert breaker.allow()
    breaker.record_failure()
    assert breaker.state is BreakerState.OPEN
    clock.now = 8
    assert not breaker.allow()


def test_success_resets_failure_count() -> None:
    """Only consecutive failures count toward opening."""
    breaker = CircuitBreaker(failure_threshold=2, clock=FakeClock())
    breaker.record_failure()
    breaker.record_success()
    breaker.record_failure()
    assert breaker.state is BreakerState.CLOSED


@pytest.mark.asyncio
async def test_redis_cache_roundtrip() -> None:
    """Values survive a set and get through JSON."""
    cache = RedisCache(FakeRedis(), ttl_s=60)
    await cache.set("k", {"a": 1})
    assert await cache.get("k") == {"a": 1}


@pytest.mark.asyncio
async def test_dead_redis_fails_open_then_stops_being_called() -> None:
    """A dead Redis returns misses and is skipped once the breaker opens."""
    client = FakeRedis()
    client.down = True
    cache = RedisCache(
        client, ttl_s=60, breaker=CircuitBreaker(failure_threshold=5, clock=FakeClock())
    )
    for _ in range(20):
        assert await cache.get("k") is None
    assert client.calls == 5
    assert cache.breaker.state is BreakerState.OPEN


@pytest.mark.asyncio
async def test_slow_redis_is_cut_off_by_timeout() -> None:
    """A stalled Redis call is abandoned at the timeout."""
    client = FakeRedis()
    client.slow = True
    cache = RedisCache(client, ttl_s=60, timeout_s=0.01)
    started = asyncio.get_running_loop().time()
    assert await cache.get("k") is None
    assert asyncio.get_running_loop().time() - started < 0.5


@pytest.mark.asyncio
async def test_redis_recovers_after_breaker_reset() -> None:
    """After the reset period a successful probe closes the breaker."""
    clock = FakeClock()
    client = FakeRedis()
    cache = RedisCache(
        client, ttl_s=60, breaker=CircuitBreaker(failure_threshold=1, reset_after_s=10, clock=clock)
    )
    client.down = True
    await cache.set("k", 1)
    assert cache.breaker.state is BreakerState.OPEN
    client.down = False
    clock.now = 11
    await cache.set("k", 2)
    assert cache.breaker.state is BreakerState.CLOSED
    assert await cache.get("k") == 2


@pytest.mark.asyncio
async def test_memory_cache_evicts_lru() -> None:
    """The least recently used entry is evicted first."""
    cache = MemoryCache(ttl_s=60, max_entries=2)
    await cache.set("a", 1)
    await cache.set("b", 2)
    await cache.get("a")
    await cache.set("c", 3)
    assert await cache.get("b") is None
    assert await cache.get("a") == 1
