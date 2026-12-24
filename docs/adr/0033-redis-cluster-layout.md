# 0033. A feature-store layout for Redis Cluster: hash-tagged users, item shards, two scripts per event

**Status:** Accepted

## Context

The online feature store ([ADR 0013](0013-online-feature-store.md)) ran on one
Redis. Its memory follows the event rate, almost all of it dedupe markers, so
a busy stream outgrows one instance. Redis Cluster spreads keys over nodes by
hash slot, but runs a Lua script only if all its keys share a slot, and the
store's one script per event touched a user's keys, nine global item tables
and a marker.

## Decision

- **Hash tags.** A user's keys share the tag `{u:<user>}`; item data is split
  into shards by `crc32(item)`, each shard one tag `{i<k>}` holding its
  tables, first-seen times, newest time and markers.
- **Two scripts per event,** an item update and, for positive events, a user
  update, each with its own dedupe marker, so each is idempotent alone.
- **One layout for one instance and for a cluster.** A setting,
  `RANKER_FEATURES_REDIS_CLUSTER`, only chooses the client.
- **256 item shards by default,** written into the store when it is made and
  read from there.
- **Scripts are loaded on every node** and run by SHA, reloaded once on
  `NOSCRIPT`.
- **Stores of the earlier layout are refused** with `StoreLayoutError`; moving
  is a rebuild under a new prefix.

## Alternatives considered

- **Client-side sharding over independent instances.** Each client must hold
  the same instance list, and rebalancing is left to me.
- **A proxy such as twemproxy or Envoy.** No multi-key Lua scripts.
- **One key per item.** Even spread, but the bulk read would fetch every item
  key and need a scan to find them.
- **A user update without a marker.** Incrementing a user's total is not
  idempotent.
- **Fewer shards.** 16 shards left one of six nodes empty for RetailRocket's
  skewed demand; 256 kept every node within 15% of the mean.

## Consequences

- On RetailRocket the store needs 280 MB on one instance against 234.6 MB:
  user markers for 185,455 positive events and longer marker keys. A
  three-node cluster needed 327 MB in all, at most 121 MB on one node.
- The bulk item read takes 237 ms on one instance and 251 ms on the cluster,
  against 213 ms; user reads stay near 0.15 ms at p50.
- The same integration tests pass against one instance and a three-node
  cluster.
- Existing stores have to be rebuilt.
- Failover and live resharding were untested here;
  [ADR 0038](0038-feature-writer-through-failover.md) tests them.
