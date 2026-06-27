# 0003. A fail-open result cache behind a circuit breaker

**Status:** Accepted

## Context

Traffic concentrates on active users, so caching full responses per user and
context saves most of the ranking work. But a cache on the request path is
also a new way to fail. The first version used the synchronous Redis client
with 250 ms timeouts; with Redis slow or down, each request could block the
event loop for half a second, stalling every other request on that worker.

## Decision

Two backends behind one async interface: an in-process LRU with a TTL, and
Redis through `redis.asyncio` with a 10 ms timeout per call. Both fail open:
any error is a cache miss, never a failed request.

Redis calls go through a consecutive-failure circuit breaker. After five
failures it opens and Redis is skipped entirely. After ten seconds it allows
one probe; success closes it, failure re-opens it. The cache key includes the
model version, so a promotion invalidates every entry without a flush.

Emergency results (`deadline_exceeded`, `pipeline_error`, `retrieval_error`)
are never written to the cache.

## Alternatives considered

- **No cache.** Simpler, but every request pays the full ranking cost.
- **Timeouts only, no breaker.** A dead Redis would still cost 10 ms on every
  request, twice (get and set).
- **Cache inside the model layer.** Caching final responses is simpler to
  reason about and to invalidate.

## Consequences

- With Redis unreachable, the service kept answering with zero errors and a
  p99 of 8.4 ms in my test.
- The service reconnects to Redis by itself once a probe succeeds, even if
  Redis was down at startup.
- Cached results can be up to five minutes old. Fresh personalisation within
  that window needs a shorter TTL or event-driven invalidation.
