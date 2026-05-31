"""Result caching.

Two backends behind one async interface. Redis is used when configured;
otherwise an in-process TTL cache. Both are fail-open: a cache problem must
never take down recommendation serving.

Redis calls go through ``redis.asyncio`` with tight timeouts and a circuit
breaker (DESIGN.md §8.4): after ``failure_threshold`` consecutive failures the
breaker opens and Redis is skipped entirely, so a dead cache costs nothing on
the hot path. After ``reset_after_s`` one probe request is let through
(half-open); success closes the breaker, failure re-opens it. This also means
the service reconnects on its own when Redis comes back.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections import OrderedDict
from collections.abc import Callable
from enum import StrEnum
from typing import Any, Protocol

from ranker.common.config import Settings
from ranker.common.logging import get_logger
from ranker.common.metrics import CACHE_BREAKER_STATE, CACHE_ERRORS


class ResultCache(Protocol):
    backend: str

    async def get(self, key: str) -> Any | None: ...
    async def set(self, key: str, value: Any) -> None: ...
    async def close(self) -> None: ...


class MemoryCache:
    backend = "memory"

    def __init__(self, ttl_s: int = 300, max_entries: int = 10_000) -> None:
        self._ttl = ttl_s
        self._max = max_entries
        self._data: OrderedDict[str, tuple[float, Any]] = OrderedDict()

    async def get(self, key: str) -> Any | None:
        entry = self._data.get(key)
        if entry is None:
            return None
        expires_at, value = entry
        if expires_at < time.monotonic():
            self._data.pop(key, None)
            return None
        self._data.move_to_end(key)
        return value

    async def set(self, key: str, value: Any) -> None:
        self._data[key] = (time.monotonic() + self._ttl, value)
        self._data.move_to_end(key)
        while len(self._data) > self._max:
            self._data.popitem(last=False)

    async def close(self) -> None:
        self._data.clear()


class BreakerState(StrEnum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


_STATE_VALUE = {BreakerState.CLOSED: 0, BreakerState.HALF_OPEN: 1, BreakerState.OPEN: 2}


class CircuitBreaker:
    """Consecutive-failure breaker. Single event loop, so no locking needed."""

    def __init__(
        self,
        failure_threshold: int = 5,
        reset_after_s: float = 10.0,
        clock: Callable[[], float] = time.monotonic,
        name: str = "redis",
    ) -> None:
        self._threshold = failure_threshold
        self._reset_after = reset_after_s
        self._clock = clock
        self._name = name
        self._failures = 0
        self._opened_at = 0.0
        self._probe_in_flight = False
        self.state = BreakerState.CLOSED
        self._publish()

    def allow(self) -> bool:
        if self.state is BreakerState.CLOSED:
            return True
        if self.state is BreakerState.OPEN:
            if self._clock() - self._opened_at < self._reset_after:
                return False
            self._transition(BreakerState.HALF_OPEN)
        # Half-open: exactly one probe at a time.
        if self._probe_in_flight:
            return False
        self._probe_in_flight = True
        return True

    def record_success(self) -> None:
        self._failures = 0
        self._probe_in_flight = False
        if self.state is not BreakerState.CLOSED:
            self._transition(BreakerState.CLOSED)

    def record_failure(self) -> None:
        self._failures += 1
        self._probe_in_flight = False
        if self.state is BreakerState.HALF_OPEN or self._failures >= self._threshold:
            self._opened_at = self._clock()
            if self.state is not BreakerState.OPEN:
                self._transition(BreakerState.OPEN)

    def _transition(self, state: BreakerState) -> None:
        previous, self.state = self.state, state
        get_logger().warning(
            "circuit breaker transition",
            extra={"fields": {"breaker": self._name, "from": previous, "to": state}},
        )
        self._publish()

    def _publish(self) -> None:
        CACHE_BREAKER_STATE.labels(self._name).set(_STATE_VALUE[self.state])


class RedisCache:
    backend = "redis"

    def __init__(
        self,
        client: Any,
        ttl_s: int,
        timeout_s: float = 0.01,
        breaker: CircuitBreaker | None = None,
    ) -> None:
        self._client = client
        self._ttl = ttl_s
        self._timeout = timeout_s
        self.breaker = breaker or CircuitBreaker()

    async def _call(self, op: str, coro_factory: Callable[[], Any]) -> Any:
        if not self.breaker.allow():
            CACHE_ERRORS.labels(op, "breaker_open").inc()
            return None
        try:
            result = await asyncio.wait_for(coro_factory(), timeout=self._timeout)
        except Exception as exc:  # fail open
            self.breaker.record_failure()
            CACHE_ERRORS.labels(op, type(exc).__name__).inc()
            get_logger().warning(
                "cache call failed",
                extra={"fields": {"backend": "redis", "op": op, "error": repr(exc)}},
            )
            return None
        self.breaker.record_success()
        return result

    async def get(self, key: str) -> Any | None:
        raw = await self._call("get", lambda: self._client.get(key))
        if raw is None:
            return None
        try:
            return json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return None

    async def set(self, key: str, value: Any) -> None:
        payload = json.dumps(value, separators=(",", ":"))
        await self._call("set", lambda: self._client.setex(key, self._ttl, payload))

    async def close(self) -> None:
        with contextlib.suppress(Exception):  # best effort on shutdown
            await self._client.aclose()


def build_cache(settings: Settings) -> ResultCache:
    """Build the configured cache. Never blocks and never raises.

    A Redis that is down at startup is not a reason to give up on Redis: the
    breaker opens after a few failed requests and probes until it recovers.
    """
    if settings.redis_url:
        try:
            import redis.asyncio as aioredis

            timeout_s = settings.redis_timeout_ms / 1000
            client = aioredis.Redis.from_url(
                settings.redis_url,
                socket_connect_timeout=timeout_s,
                socket_timeout=timeout_s,
            )
            get_logger().info("result cache: redis")
            return RedisCache(
                client,
                ttl_s=settings.cache_ttl_s,
                timeout_s=timeout_s,
                breaker=CircuitBreaker(
                    failure_threshold=settings.breaker_failure_threshold,
                    reset_after_s=settings.breaker_reset_s,
                ),
            )
        except Exception as exc:
            get_logger().warning(
                "redis client could not be created, using memory cache",
                extra={"fields": {"error": repr(exc)}},
            )

    get_logger().info("result cache: memory")
    return MemoryCache(ttl_s=settings.cache_ttl_s, max_entries=settings.cache_max_entries)
