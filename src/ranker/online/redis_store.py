"""Online feature store in Redis, on one instance or a Redis Cluster.

    <prefix>:ref                       reference instant (epoch seconds) for every counter
    <prefix>:shards                    number of item shards, fixed when the store is made
    <prefix>:heartbeat                 wall time of the feature writer's last poll
    <prefix>:{i<k>}:t:<table>          hash: item (or surface|item, locale|item) -> counter
    <prefix>:{i<k>}:first_seen         hash: item -> first event time
    <prefix>:{i<k>}:newest             time of the newest event applied to shard k
    <prefix>:{i<k>}:seen:<event_id>    dedupe marker of the item update, with a TTL
    <prefix>:{u:<user>}:h              sorted set of the last N positives, score = time
    <prefix>:{u:<user>}:a              hash: total, last
    <prefix>:{u:<user>}:seen:<event_id> dedupe marker of the user update, with a TTL

An item belongs to shard ``crc32(item) % shards``. The braces are Redis Cluster hash
tags: every key one script touches shares a tag, so each script runs on one node. An
event is two updates, each one Lua script with its own dedupe marker: the item update,
and for positive events the user update. Each is atomic and idempotent on its own, so
redelivered events, a writer that died between the two, and concurrent writers all
leave the same state.
"""

from __future__ import annotations

import asyncio
import zlib
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime
from typing import Any

import redis.asyncio as aioredis
from redis.asyncio.cluster import RedisCluster
from redis.exceptions import NoScriptError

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

ITEM_SCRIPT = """
if not redis.call('SET', KEYS[1], '1', 'NX', 'EX', ARGV[1]) then return 0 end
local item, ts = ARGV[2], tonumber(ARGV[3])
local first = redis.call('HGET', KEYS[2], item)
if (not first) or tonumber(first) > ts then redis.call('HSET', KEYS[2], item, ARGV[3]) end
local newest = redis.call('GET', KEYS[3])
if (not newest) or tonumber(newest) < ts then redis.call('SET', KEYS[3], ARGV[3]) end
for i = 4, #KEYS do
  redis.call('HINCRBYFLOAT', KEYS[i], ARGV[2 * i - 4], ARGV[2 * i - 3])
end
return 1
"""

USER_SCRIPT = """
if not redis.call('SET', KEYS[1], '1', 'NX', 'EX', ARGV[1]) then return 0 end
local ts = tonumber(ARGV[3])
redis.call('ZADD', KEYS[2], ts, ARGV[2])
redis.call('ZREMRANGEBYRANK', KEYS[2], 0, -(tonumber(ARGV[4]) + 1))
redis.call('HINCRBY', KEYS[3], 'total', 1)
local last = redis.call('HGET', KEYS[3], 'last')
if (not last) or tonumber(last) < ts then redis.call('HSET', KEYS[3], 'last', ARGV[3]) end
return 1
"""


class StoreLayoutError(RuntimeError):
    """The store was written with a key layout this code does not read."""


def connect(url: str, *, cluster: bool = False, **kwargs: Any) -> Any:
    """An async client for ``url``: a Redis Cluster client if ``cluster``, else a plain one."""
    if cluster:
        return RedisCluster.from_url(url, **kwargs)
    return aioredis.from_url(url, **kwargs)


def shard_of(item: str, shards: int) -> int:
    """The shard that holds ``item``."""
    return zlib.crc32(item.encode("utf-8")) % shards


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
        item_shards: int = 256,
        timeout_s: float = 0.005,
        breaker: CircuitBreaker | None = None,
    ) -> None:
        """Use ``client`` (``redis.asyncio``, plain or cluster) under ``prefix``; a new
        store gets ``item_shards`` shards; reads time out after ``timeout_s``."""
        if item_shards < 1:
            raise ValueError("item_shards must be at least 1")
        self._client = client
        self._prefix = prefix
        self.history_len = history_len
        self._dedupe_ttl = dedupe_ttl_s
        self._new_shards = item_shards
        self._timeout = timeout_s
        self.breaker = breaker or CircuitBreaker(name="features")
        self._shas: tuple[str, str] | None = None
        self.ref: float | None = None
        self.shards: int | None = None

    def _key(self, *parts: str) -> str:
        """A key under the store prefix."""
        return ":".join((self._prefix, *parts))

    def _item_key(self, shard: int, *parts: str) -> str:
        """A key of item shard ``shard``."""
        return self._key(f"{{i{shard}}}", *parts)

    def _user_key(self, user_id: str, *parts: str) -> str:
        """A key of user ``user_id``."""
        return self._key(f"{{u:{user_id}}}", *parts)

    async def init_ref(self, default: datetime | float) -> float:
        """Set the reference instant and the shard count if unset, then load them."""
        await self._client.set(self._key("shards"), str(self._new_shards), nx=True)
        await self._client.set(self._key("ref"), repr(epoch(default)), nx=True)
        ref = await self.load_ref()
        assert ref is not None
        return ref

    async def bootstrap_state(self) -> str | None:
        """The bootstrap marker (``"running"`` or ``"done"``), or ``None`` if absent."""
        value = await self._client.get(self._key("bootstrap"))
        return None if value is None else _text(value)

    async def set_bootstrap_state(self, state: str) -> None:
        """Set the bootstrap marker to ``"running"`` or ``"done"``."""
        if state not in ("running", "done"):
            raise ValueError("bootstrap state must be running or done")
        await self._client.set(self._key("bootstrap"), state)

    async def load_ref(self) -> float | None:
        """Load the reference instant and shard count; ``None`` if no writer has initialized
        the store. Raises ``StoreLayoutError`` for a store with no shard count, which an
        older writer made."""
        ref = await self._client.get(self._key("ref"))
        shards = await self._client.get(self._key("shards"))
        if ref is not None and shards is None:
            raise StoreLayoutError(
                f"the store under {self._prefix!r} uses an older key layout; "
                "rebuild it under a new prefix or after clearing this one"
            )
        self.ref = None if ref is None else float(_text(ref))
        self.shards = None if shards is None else int(_text(shards))
        return self.ref

    async def _scripts(self) -> tuple[str, str]:
        """The SHA-1s of the item and user scripts, loaded on every node."""
        if self._shas is None:
            item = await self._client.script_load(ITEM_SCRIPT)
            user = await self._client.script_load(USER_SCRIPT)
            self._shas = (_text(item), _text(user))
        return self._shas

    async def apply_many(self, events: Iterable[Mapping[str, Any]]) -> int:
        """Apply events in one pipeline; the number that were new. Requires ``init_ref``.
        Reloads the scripts and retries once if a node has lost them."""
        return sum(await self.apply_many_applied(events))

    async def apply_many_applied(self, events: Iterable[Mapping[str, Any]]) -> list[bool]:
        """Apply events in one pipeline; whether each event was newly applied. Requires
        ``init_ref``. Reloads the scripts and retries once if a node has lost them."""
        events = list(events)
        try:
            return await self._apply(events)
        except NoScriptError:
            self._shas = None
            return await self._apply(events)

    async def _apply(self, events: list[Mapping[str, Any]]) -> list[bool]:
        """One pipeline of item updates, and user updates for positive events."""
        if self.ref is None or self.shards is None:
            raise RuntimeError("init_ref must run before writes")
        item_sha, user_sha = await self._scripts()
        pipe = self._client.pipeline(transaction=False)
        spans: list[tuple[int, int | None]] = []
        queued = 0
        for event in events:
            u = event_update(event, self.ref)
            shard = shard_of(u.item_id, self.shards)
            keys = [
                self._item_key(shard, "seen", u.event_id),
                self._item_key(shard, "first_seen"),
                self._item_key(shard, "newest"),
                *(self._item_key(shard, "t", table) for table, _, _ in u.counters),
            ]
            args: list[Any] = [self._dedupe_ttl, u.item_id, repr(u.ts)]
            for _, field, delta in u.counters:
                args += [field, repr(delta)]
            item_index = queued
            pipe.evalsha(item_sha, len(keys), *keys, *args)
            queued += 1
            user_index = None
            if u.positive:
                user_keys = [
                    self._user_key(u.user_id, "seen", u.event_id),
                    self._user_key(u.user_id, "h"),
                    self._user_key(u.user_id, "a"),
                ]
                member = f"{u.event_id}{SEP}{u.item_id}"
                user_index = queued
                pipe.evalsha(
                    user_sha, 3, *user_keys, self._dedupe_ttl, member, repr(u.ts), self.history_len
                )
                queued += 1
            spans.append((item_index, user_index))
        if not spans:
            return []
        replies = await pipe.execute()
        return [
            int(replies[item]) == 1 or (user is not None and int(replies[user]) == 1)
            for item, user in spans
        ]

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
        except asyncio.CancelledError:
            self.breaker.release()
            raise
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
        pipe.zrevrange(self._user_key(user_id, "h"), 0, self.history_len - 1)
        pipe.hmget(self._user_key(user_id, "a"), "total", "last")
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
        """(used memory, maxmemory) in bytes of the server, or of the cluster primary
        closest to its limit; maxmemory 0 means no limit. Raises on Redis errors."""
        if isinstance(self._client, RedisCluster):
            nodes = await self._client.info("memory", target_nodes=RedisCluster.PRIMARIES)
            infos = list(nodes.values())
        else:
            infos = [await self._client.info("memory")]
        usage = [(int(i["used_memory"]), int(i.get("maxmemory", 0))) for i in infos]
        return max(usage, key=lambda u: u[0] / u[1] if u[1] else 0.0)

    async def primaries(self) -> frozenset[str]:
        """The replication IDs of the server, or of every cluster primary. A primary that
        is promoted or restarts gets a new one. Raises on Redis errors."""
        if isinstance(self._client, RedisCluster):
            nodes = await self._client.info("replication", target_nodes=RedisCluster.PRIMARIES)
            infos = list(nodes.values())
        else:
            infos = [await self._client.info("replication")]
        return frozenset(_text(i["master_replid"]) for i in infos)

    async def freshness(self) -> tuple[float | None, float | None]:
        """(newest event time over every shard, writer heartbeat), each ``None`` if never
        written. Raises on Redis errors."""
        if self.shards is None and await self.load_ref() is None:
            beat = await self._client.get(self._key("heartbeat"))
            return None, None if beat is None else float(_text(beat))
        assert self.shards is not None
        pipe = self._client.pipeline(transaction=False)
        for shard in range(self.shards):
            pipe.get(self._item_key(shard, "newest"))
        pipe.get(self._key("heartbeat"))
        *newest, beat = await pipe.execute()
        times = [float(_text(t)) for t in newest if t is not None]
        return (
            max(times) if times else None,
            None if beat is None else float(_text(beat)),
        )

    async def state(self, as_of: datetime | float) -> FeatureState:
        """Every item aggregate decayed to ``as_of``. Raises on Redis errors.

        Decoding runs in a worker thread so a large catalog does not stall the event loop.
        """
        if self.ref is None and await self.load_ref() is None:
            raise RuntimeError("feature store has no reference instant; no writer has run")
        assert self.ref is not None and self.shards is not None
        pipe = self._client.pipeline(transaction=False)
        for shard in range(self.shards):
            for name in TABLES:
                pipe.hgetall(self._item_key(shard, "t", name))
            pipe.hgetall(self._item_key(shard, "first_seen"))
        replies = await pipe.execute()
        return await asyncio.to_thread(_decode_state, replies, self.ref, epoch(as_of))


def _decode_state(replies: list[dict[Any, Any]], ref: float, as_of: float) -> FeatureState:
    """A ``FeatureState`` from the ``HGETALL`` replies of every shard: ``TABLES`` then
    first-seen, shard after shard."""
    tables: dict[str, dict[str, float]] = {name: {} for name in TABLES}
    first_seen: dict[str, float] = {}
    width = len(TABLES) + 1
    for start in range(0, len(replies), width):
        *shard_tables, shard_first = replies[start : start + width]
        for name, reply in zip(TABLES, shard_tables, strict=True):
            tables[name].update((_text(k), float(_text(v))) for k, v in reply.items())
        first_seen.update((_text(k), float(_text(v))) for k, v in shard_first.items())
    return materialize(tables, first_seen, ref, as_of)
