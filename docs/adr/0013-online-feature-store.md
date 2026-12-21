# 0013. An online feature store in Redis with reference-time counters

**Status:** Accepted

## Context

Serving read user history and the ranker's aggregates from the artifacts, so
they were as old as the last build, while offline evaluation gave each request
its history up to the request time. New users had no history at all until a
rebuild. The ranker also needs item popularity that changes during the day.

## Decision

- **Store.** A dedicated Redis instance (`noeviction`, append-only file),
  separate from the result cache.
- **Counters.** Each decayed counter is a sum of `2 ^ ((t_event − ref) /
  half_life)` against a fixed reference instant, so events are additive and
  order-independent, and the value at any time is one multiplication away.
- **Writes.** A feature writer follows the event stream and applies each event
  with one Lua script, deduplicated by event id for seven days. It bootstraps
  from the latest snapshot.
- **Reads.** Serving reads the user (history, count, last time) per request
  with a 5 ms timeout behind a circuit breaker, and re-reads all item
  aggregates every 30 seconds in the background. Any failure falls back to
  artifact features.
- **One feature definition.** `feature_matrix` reads a `FeatureView`, which
  the offline state, the replayed store and the Redis-backed state all
  implement.
- **Training to match.** The ranker trains on features replayed to each
  request (`point_in_time`), which is what the store serves.

## Alternatives considered

- **Feast.** A full feature platform. For 24 features computed by one
  function, it would duplicate their definitions in its own configuration.
- **Per-pod in-memory state fed from the topic.** No network hop, but every
  replica holds every user and must replay the stream to start.
- **Decay on write (`value, last_update`).** Needs a read-modify-write per
  event and is wrong when events arrive out of order.
- **Sharing the cache's Redis.** Its LRU eviction would silently drop features.
- **Training on frozen features and serving fresh ones.** Measured on
  synthetic data, the difference is within one point either way, but it is a
  skew by construction. Training on what serving reads removes it.

## Consequences

- Replayed online features equal offline features to 3.5e-15 relative, and
  Redis with shuffled writes equals in-order memory writes to 2.5e-12. Tests
  hold both.
- A user read adds about 0.2 ms at the median.
- Users who arrive after a build are retrieved and ranked from their first
  positive event.
- No quality gain is measurable on synthetic data, whose users and items do
  not change over time.
- Counters must be rebuilt within about 900 days of the reference instant.
- The store needed one Redis instance and a writer process. Both run in
  Docker Compose, and in Kubernetes since
  [ADR 0031](0031-online-features-in-kubernetes.md). Since
  [ADR 0033](0033-redis-cluster-layout.md) the store also runs on a Redis
  Cluster.
