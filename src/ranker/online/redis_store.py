"""Online feature store in Redis.

    <prefix>:ref                  reference instant (epoch seconds) for every counter
    <prefix>:t:<table>            hash: item (or surface|item, locale|item) -> referenced counter
    <prefix>:first_seen           hash: item -> first event time
    <prefix>:newest               time of the newest event applied
    <prefix>:heartbeat            wall time of the feature writer's last poll
    <prefix>:u:<user>:h           sorted set of the last N positives, score = time
    <prefix>:u:<user>             hash: total, last
    <prefix>:seen:<event_id>      dedupe marker with a TTL

One Lua script applies an event atomically, so concurrent writers and
redelivered events within the dedupe TTL leave the same state.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime
from typing import Any

from ranker.common.breaker import CircuitBreaker
from ranker.common.logging import get_logger
from ranker.common.metrics import FEATURE_ERRORS
from ranker.online.store import (
    TABLE_HALF_LIFE,
    UserFeatures,
    epoch,
    event_update,
    materialize,
)
from ranker.ranking.features import FeatureState

SEP = "\x1f"
TABLES = tuple(sorted(TABLE_HALF_LIFE))

APPLY_SCRIPT = """
if not redis.call('SET', KEYS[1], '1', 'NX', 'EX', ARGV[1]) then return 0 end
local item, ts = ARGV[2], tonumber(ARGV[4])
local first = redis.call('HGET', KEYS[4], item)
if (not first) or tonumber(first) > ts then redis.call('HSET', KEYS[4], item, ARGV[4]) end
local newest = redis.call('GET', KEYS[5])
if (not newest) or tonumber(newest) < ts then redis.call('SET', KEYS[5], ARGV[4]) end
if ARGV[6] == '1' then
  redis.call('ZADD', KEYS[2], ts, ARGV[3])
  redis.call('ZREMRANGEBYRANK', KEYS[2], 0, -(tonumber(ARGV[5]) + 1))
  redis.call('HINCRBY', KEYS[3], 'total', 1)
  local last = redis.call('HGET', KEYS[3], 'last')
  if (not last) or tonumber(last) < ts then redis.call('HSET', KEYS[3], 'last', ARGV[4]) end
end
for i = 6, #KEYS do
  redis.call('HINCRBYFLOAT', KEYS[i], ARGV[2 * i - 5], ARGV[2 * i - 4])
end
return 1
"""


def _text(value: Any) -> str:
    """A Redis reply as ``str``."""
    return value.decode() if isinstance(value, bytes) else str(value)


class RedisFeatureStore:
    """Async online store. Writes are for the feature writer; reads fail open for serving."""

    def __init__(
        self,
        client: Any,
        *,
        prefix: str = "feat",
        history_len: int = 20,
        dedupe_ttl_s: int = 7 * 86_400,
        timeout_s: float = 0.005,
        breaker: CircuitBreaker | None = None,
    ) -> None:
        """Use ``client`` (``redis.asyncio``) under ``prefix``; reads time out after
        ``timeout_s``."""
        self._client = client
        self._prefix = prefix
        self.history_len = history_len
        self._dedupe_ttl = dedupe_ttl_s
        self._timeout = timeout_s
        self.breaker = breaker or CircuitBreaker(name="features")
        self._script = client.register_script(APPLY_SCRIPT)
        self.ref: float | None = None

    def _key(self, *parts: str) -> str:
        """A key under the store prefix."""
        return ":".join((self._prefix, *parts))

    async def init_ref(self, default: datetime | float) -> float:
        """Set the reference instant if unset, then load it."""
        await self._client.set(self._key("ref"), repr(epoch(default)), nx=True)
        self.ref = float(_text(await self._client.get(self._key("ref"))))
        return self.ref

    async def load_ref(self) -> float | None:
        """Load the reference instant; ``None`` if no writer has initialized the store."""
        raw = await self._client.get(self._key("ref"))
        self.ref = None if raw is None else float(_text(raw))
        return self.ref

    async def apply_many(self, events: Iterable[Mapping[str, Any]]) -> int:
        """Apply events in one pipeline; the number that were new. Requires ``init_ref``."""
        if self.ref is None:
            raise RuntimeError("init_ref must run before writes")
        pipe = self._client.pipeline(transaction=False)
        count = 0
        for event in events:
            u = event_update(event, self.ref)
            keys = [
                self._key("seen", u.event_id),
                self._key("u", u.user_id, "h"),
                self._key("u", u.user_id),
                self._key("first_seen"),
                self._key("newest"),
                *(self._key("t", table) for table, _, _ in u.counters),
            ]
            args: list[Any] = [
                self._dedupe_ttl,
                u.item_id,
                f"{u.event_id}{SEP}{u.item_id}",
                repr(u.ts),
                self.history_len,
                "1" if u.positive else "0",
            ]
            for _, key, delta in u.counters:
                args += [key, repr(delta)]
            await self._script(keys=keys, args=args, client=pipe)
            count += 1
        if not count:
            return 0
        return sum(int(r) for r in await pipe.execute())

    async def close(self) -> None:
        """Close the connection pool."""
        await self._client.aclose()

    async def _read(self, op: str, factory: Callable[[], Any]) -> Any:
        """Run a read through the breaker and timeout; ``None`` on failure."""
        if not self.breaker.allow():
            FEATURE_ERRORS.labels(op, "breaker_open").inc()
            return None
        try:
            result = await asyncio.wait_for(factory(), timeout=self._timeout)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            self.breaker.record_failure()
            FEATURE_ERRORS.labels(op, type(exc).__name__).inc()
            get_logger().warning(
                "feature store read failed",
                extra={"fields": {"op": op, "error": repr(exc)}},
            )
            return None
        self.breaker.record_success()
        return result

    async def _user_reply(self, user_id: str) -> list[Any]:
        """History and aggregates for one user in one round trip."""
        pipe = self._client.pipeline(transaction=False)
        pipe.zrevrange(self._key("u", user_id, "h"), 0, self.history_len - 1)
        pipe.hmget(self._key("u", user_id), "total", "last")
        return list(await pipe.execute())

    async def user(self, user_id: str) -> UserFeatures | None:
        """The user's online features; ``None`` if absent or the store is unavailable."""
        reply = await self._read("user", lambda: self._user_reply(user_id))
        if reply is None:
            return None
        members, (total, last) = reply
        if total is None:
            return None
        history = tuple(_text(m).rsplit(SEP, 1)[1] for m in members)
        return UserFeatures(history, int(_text(total)), float(_text(last)))

    async def heartbeat(self, at: float) -> None:
        """Record that the writer was alive at epoch seconds ``at``."""
        await self._client.set(self._key("heartbeat"), repr(at))

    async def memory_use(self) -> tuple[int, int]:
        """(used memory, maxmemory) of the Redis server in bytes; maxmemory 0 means no limit.
        Raises on Redis errors."""
        info = await self._client.info("memory")
        return int(info["used_memory"]), int(info.get("maxmemory", 0))

    async def freshness(self) -> tuple[float | None, float | None]:
        """(newest event time, writer heartbeat), each ``None`` if never written. Raises on
        Redis errors."""
        newest, beat = await self._client.mget(self._key("newest"), self._key("heartbeat"))
        return (
            None if newest is None else float(_text(newest)),
            None if beat is None else float(_text(beat)),
        )

    async def state(self, as_of: datetime | float) -> FeatureState:
        """Every item aggregate decayed to ``as_of``. Raises on Redis errors.

        Decoding runs in a worker thread so a large catalog does not stall the event loop.
        """
        if self.ref is None and await self.load_ref() is None:
            raise RuntimeError("feature store has no reference instant; no writer has run")
        assert self.ref is not None
        pipe = self._client.pipeline(transaction=False)
        for name in TABLES:
            pipe.hgetall(self._key("t", name))
        pipe.hgetall(self._key("first_seen"))
        replies = await pipe.execute()
        return await asyncio.to_thread(_decode_state, replies, self.ref, epoch(as_of))


def _decode_state(replies: list[dict[Any, Any]], ref: float, as_of: float) -> FeatureState:
    """A ``FeatureState`` from the ``HGETALL`` replies for ``TABLES`` then first-seen."""
    tables = {
        name: {_text(k): float(_text(v)) for k, v in reply.items()}
        for name, reply in zip(TABLES, replies[:-1], strict=True)
    }
    first_seen = {_text(k): float(_text(v)) for k, v in replies[-1].items()}
    return materialize(tables, first_seen, ref, as_of)
