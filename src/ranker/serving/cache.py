"""Result caching.

Two backends behind one interface. Redis is used when configured and reachable;
otherwise we fall back to an in-process TTL cache. Both are fail-open: a cache
problem must never take down recommendation serving.
"""

from __future__ import annotations

import json
import time
from collections import OrderedDict
from typing import Any, Protocol

from ranker.common.config import Settings
from ranker.common.logging import get_logger


class ResultCache(Protocol):
    def get(self, key: str) -> Any | None: ...
    def set(self, key: str, value: Any) -> None: ...


class MemoryCache:
    def __init__(self, ttl_s: int = 300, max_entries: int = 10_000) -> None:
        self._ttl = ttl_s
        self._max = max_entries
        self._data: OrderedDict[str, tuple[float, Any]] = OrderedDict()

    def get(self, key: str) -> Any | None:
        entry = self._data.get(key)
        if entry is None:
            return None
        expires_at, value = entry
        if expires_at < time.monotonic():
            self._data.pop(key, None)
            return None
        self._data.move_to_end(key)
        return value

    def set(self, key: str, value: Any) -> None:
        self._data[key] = (time.monotonic() + self._ttl, value)
        self._data.move_to_end(key)
        while len(self._data) > self._max:
            self._data.popitem(last=False)


class RedisCache:
    def __init__(self, client: Any, ttl_s: int) -> None:
        self._client = client
        self._ttl = ttl_s

    def get(self, key: str) -> Any | None:
        try:
            raw = self._client.get(key)
        except Exception as exc:  # fail open
            get_logger().warning(
                "cache get failed", extra={"fields": {"backend": "redis", "error": str(exc)}}
            )
            return None
        if raw is None:
            return None
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return None

    def set(self, key: str, value: Any) -> None:
        try:
            self._client.setex(key, self._ttl, json.dumps(value, separators=(",", ":")))
        except Exception as exc:  # fail open
            get_logger().warning(
                "cache set failed", extra={"fields": {"backend": "redis", "error": str(exc)}}
            )


def build_cache(settings: Settings) -> ResultCache:
    if settings.redis_url:
        try:
            import redis

            client = redis.Redis.from_url(
                settings.redis_url,
                socket_connect_timeout=0.25,
                socket_timeout=0.25,
            )
            client.ping()
            get_logger().info("result cache: redis")
            return RedisCache(client, settings.cache_ttl_s)
        except Exception as exc:
            get_logger().warning(
                "redis unavailable, using memory cache",
                extra={"fields": {"error": str(exc)}},
            )

    get_logger().info("result cache: memory")
    return MemoryCache(ttl_s=settings.cache_ttl_s, max_entries=settings.cache_max_entries)
