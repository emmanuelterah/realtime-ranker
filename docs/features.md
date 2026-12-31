# Online features

The retriever and the ranker both depend on what a user did recently and on how
items have been doing lately. Until the online store existed, serving read both
from the artifacts, so they were exactly as old as the last build. A user's
clicks since then were invisible. A user who signed up after the build had no
history at all and got popularity. Offline evaluation, meanwhile, gave every
request its true history up to the request time. Serving and evaluation were
not computing the same thing.

The online store keeps those features current from the event stream. It holds:

- **For each item:** decayed counts of positives at 1, 7 and 30 days, views,
  add-to-carts, impressions, and positives per surface and per locale.
- **For each user:** the last 20 positive items, the positive count and the
  time of the last positive.

Serving reads it in two ways. It reads the user's features on every request,
with a 5 ms timeout. It re-reads every item aggregate every 30 seconds in the
background.

```
events ─► feature writer ─► Redis (online store) ◄── per request: one user read
  │          (Lua, dedupe)           ▲                └─► retrieval history, ranker user features
  │                                  └── every 30 s: all item aggregates ─► ranker item features
  └─► ingestion ─► offline store ─► snapshot ─► bootstrap of the writer
```

## One definition, two implementations

The ranker's features are defined once, in `feature_matrix`, over a small
`FeatureView` interface: item aggregates, surface and locale popularity, and
user aggregates. Four things implement that interface:

| Implementation | Used by |
|---|---|
| `FeatureState` | Offline training with frozen features, and the artifact fallback in serving |
| `OnlineView` over `MemoryFeatureStore` | Offline replay: features as the store held them at each request |
| `FeatureState` read from `RedisFeatureStore` | Serving, item aggregates refreshed every 30 s |
| `UserOverlay` | Serving: the item aggregates above plus the user's online aggregates |

Because the formulas live in one function, there is nothing to keep in sync
between the online and offline paths except the aggregates themselves. The
parity tests below check that those agree.

## Decayed counters that never need rewriting

A popularity feature is a sum over past events of `0.5 ^ (age / half_life)`.
Stored naively, every counter would need rewriting whenever time passes, and
two writers updating the same item would race.

I store each counter as a sum of `2 ^ ((t_event − ref) / half_life)` instead,
against a reference instant `ref` fixed when the store is first written. To
read the counter at time `t`, I multiply by `2 ^ ((ref − t) / half_life)`. The
result equals the offline sum, but now:

- an event's contribution is a plain `HINCRBYFLOAT`, computed once and never
  revisited;
- additions commute, so events can arrive in any order, from any number of
  writers;
- reading at any instant is one multiplication per table.

The cost is range. `2 ^ x` overflows a double near `x = 1024`. For the one-day
half-life that means about 1,000 days either side of `ref`. The store refuses
an event more than 900 days away and asks to be rebuilt; rebuilding from a
snapshot sets a new reference.

The alternative I rejected was storing `(value, last_update)` pairs and
decaying on write. It needs a read-modify-write for every event, and it gives
the wrong answer when events arrive out of order.

## The Redis layout

```
feat:ref                         reference instant
feat:shards                      number of item shards (256), fixed when the store is made
feat:heartbeat                   wall time of the writer's last poll, every 10 s
feat:{i<k>}:t:<table>            hash, item -> referenced counter (9 tables per shard)
feat:{i<k>}:first_seen           hash, item -> first event time
feat:{i<k>}:newest               time of the newest event applied to shard k
feat:{i<k>}:seen:<event_id>      dedupe marker of the item update, 7-day TTL
feat:{u:<user>}:h                sorted set of the last 20 positives, score = event time
feat:{u:<user>}:a                hash: total, last
feat:{u:<user>}:seen:<event_id>  dedupe marker of the user update, 7-day TTL
```

An item lives in shard `crc32(item) % 256`. The part in braces is a Redis
Cluster hash tag: keys with the same tag hash to the same slot, so they live
on the same node. Every key one script touches shares a tag, which is what
lets the store run on a Redis Cluster as well as on one instance
([below](#redis-cluster)).

An event is applied as two Lua scripts, each atomic. The item update sets its
dedupe marker (or returns if it already exists), lowers `first_seen` and
raises `newest` if needed, and adds each counter delta. For a positive event
the user update sets its own marker, adds the positive to the user's sorted
set and trims it to 20, and updates `total` and `last`. Each has its own
marker, so each is idempotent on its own: a writer that dies between the two
applies only the missing one when the event is redelivered. Python computes
the deltas, so the scripts do no floating-point work beyond the additions.

History is a sorted set scored by event time, not a list. A late event lands
in the right place instead of at the head. Members are `event_id␟item_id`, so
ties at the same timestamp order by event id, matching the offline query's
`ORDER BY ts DESC, event_id DESC`.

Because increments commute and redeliveries are dropped by the markers, the
writer can run with at-least-once delivery, and two writers can share a
topic. A redelivery older than the 7-day marker TTL would be counted twice;
that is the window within which the stream must not replay.

### Why Redis, and why a separate instance

The serving process already talks to Redis for the result cache, through the
same async client, timeout and circuit breaker. A user read is two commands in
one pipeline: about 0.3 ms at p50 locally. Item aggregates are read in bulk
off the request path; for the 400-item synthetic catalog a full read took
about 21 ms with the earlier single-instance layout.

I considered three alternatives:

- **Feast.** It provides a registry, materialization jobs and online/offline
  retrieval. For 24 features computed by one function, it would add a
  configuration layer and a second definition of each feature.
- **An in-process store fed by each pod consuming the topic.** No network hop,
  but every replica holds every user, start-up means replaying the stream, and
  replicas disagree while catching up.
- **A key-value store with persistence guarantees (DynamoDB, Cassandra).**
  Right at a larger scale. Here they would add latency and operational weight
  with no benefit.

The online store must not share an instance with the cache. The cache runs
with `allkeys-lru` and will evict whatever it likes under memory pressure. The
feature store runs with `noeviction` and an append-only file. In Docker Compose
it is the separate `features-redis` service.

## The feature writer

`python -m ranker.ingestion.features` follows the event stream (a JSONL file
or the Kafka topic), validates each message with the same validator as
ingestion, and writes batches of up to 2,000 events through one Redis pipeline.
It commits source offsets only after a batch is written. A call that fails
on a connection, cluster or read-only-replica error is retried for up to two
minutes, and a replaced Redis primary makes it replay the last 15 minutes of
the stream ([failover](#failover-and-moving-slots)). After every poll,
with or without messages, it writes a heartbeat at most every 10 seconds, so
serving can tell a dead writer from a quiet stream
([Monitoring](monitoring.md#freshness)).

With `--bootstrap`, it first loads every event in the latest snapshot, oldest
first, which also sets the reference instant. The stream then repeats events
the snapshot already contained, and the dedupe markers drop them. A store is
filled only when it is empty or an earlier fill was interrupted: the writer
sets a `running` bootstrap marker before filling and `done` after, so a crash
mid-fill resumes with the store's dedupe instead of skipping the fill. A
finished fill is skipped, and a non-empty store from before markers existed
keeps the old skip rule, so Docker Compose starting the writer with
`--bootstrap` on every restart never counts every snapshot event twice. After
bootstrapping the synthetic snapshot, replaying the full event file applied 0
of 62,925 events; CI checks the same thing on every run.

Outcome counts (impressions, clicks and conversions per model version) only
see events that were newly applied to the store. A replayed or redelivered
batch is deduplicated before tracking, so it cannot double-count an
impression or a list.

Locally it writes about 12,000 events per second to a Redis on the same
machine: 62,925 events in 5.1 seconds, using 9.6 MB of Redis memory.

With `--metrics-port`, it serves Prometheus metrics: events by result
(`ranker_feature_writer_events_total`), retries and replays
(`ranker_feature_writer_retries_total`, `ranker_feature_writer_rewinds_total`),
and click-through and conversion per
model version, counted from the impressions and interactions it reads
([Monitoring](monitoring.md#outcomes)).

The writer needs DuckDB (for the bootstrap) and confluent-kafka, which are not
in the serving image. The Dockerfile has a second target, `jobs`, that
installs the core and offline groups for it.

## Serving

When `RANKER_FEATURES_REDIS_URL` is set and a retrieval artifact is loaded:

1. **At start-up** the service reads every item aggregate once. If Redis is
   unreachable, it starts anyway on artifact features.
2. **Every 30 seconds** a background task re-reads them. Decoding runs in a
   worker thread so a large catalog does not stall the event loop. A failed
   refresh keeps the previous aggregates. The same read fetches the newest
   event time and the writer heartbeat, and each is exported as a timestamp
   gauge ([Monitoring](monitoring.md#freshness)).
3. **On a cache miss** the handler reads the user's features, with a 5 ms
   timeout behind its own circuit breaker. The online history drives retrieval
   and the ranker's history features; the online count and last time drive
   the ranker's user features.
4. **If the read fails or the user has no events**, history and user
   aggregates come from the artifacts, as before.
   `ranker_feature_source_total{source}` counts which source each request
   used.

A user absent from the artifacts used to get popularity with `no_history`.
With online history they are retrieved and ranked as soon as their first
positive event is written. For that reason, when the online store is enabled,
`no_history` results are no longer cached: the history may appear seconds
later.

## Parity

The store is only useful if it computes what training computed. Three tests
check that:

| Test | Asserts |
|---|---|
| `tests/unit/test_online_store.py::test_memory_store_matches_offline_state` | On 400 random events, every feature row from the store equals the one from `FeatureState.build` within 1e-9 relative |
| `tests/leakage/test_feature_parity.py::test_online_store_equals_offline_features_at_each_request` | At sampled requests in a synthetic snapshot, the replayed store's features and history equal the offline features and the dataset's history for that request |
| `tests/integration/test_redis_features.py::test_redis_matches_memory_whatever_the_order` | Shuffled writes to a real Redis give the same features and histories as in-order writes to the memory store; redelivered events apply 0 times |

On the full synthetic snapshot I ran the same comparison at 30 sampled test
requests. The largest relative difference across all 24 features was 3.5e-15,
and every history matched. Against Redis, with all 62,925 events written in
random order, the largest absolute difference in any counter was 2.5e-12, and
500 of 500 user histories matched.

## What it changed in the results

To measure the ranker the way serving now runs it, I added a feature mode to
training and evaluation. `point_in_time` replays the event stream into a
`MemoryFeatureStore` and reads features as of each request, strictly before
it. The same mode is used for training requests (non-held-out users, events
before the label cutoff) and for evaluation. `frozen` is the previous
behaviour.

Test split, all requests, NDCG@10:

| Training features | Scored with frozen features | Scored with online features |
|---|---:|---:|
| Frozen, seed 13 | +11.9% | +11.4% |
| Point in time, seed 13 | +11.2% | +11.4% |
| Frozen, seed 1 / 2 | +11.4% / +12.0% | +11.8% / +11.4% |
| Point in time, seed 1 / 2 | +11.2% / +10.1% | +12.1% / +11.6% |

Lifts are over the two-tower order (0.4446), with the ranker at 80 trees. The
cells are all within about one point of each other, except point-in-time
training scored with frozen features at seed 2. On the validation split the
two training modes averaged +16.1% and +16.2% over three seeds. Validation
cannot separate them, so I chose on design: the ranking config trains with
point-in-time features because that is what serving reads, which removes the
skew by construction. The model trained that way loses up to a point when
scored with frozen features, which is what happens in serving when Redis is
down.

I also measured what stale history costs. I re-scored the 807 test requests
with each user's history as of the cutoff instead of as of the request, which
is what serving did before. Half the requests (407) had a different history,
a median of 2.2 days old. NDCG@10 barely moved: 0.4446 to 0.4439 for
two-tower, and 0.4974 to 0.4964 for the ranker trained on frozen features.

The synthetic data explains both results. Each synthetic user has a fixed
category preference and is active for the whole month, and item popularity
does not trend. Two more days of history say little that the first 25 days
did not, and no user arrives after the build. So the online store's
benefits, current history for active users and personalization for new
ones, cannot show up as a metric gain on this data. What the measurements do
establish is that the online path computes the same features as the offline
path, and that switching between them costs at most about a point of ranking
quality. That matters because serving switches to the frozen artifact
whenever Redis is unavailable.

## Latency

The cloud workspace has two cores. The API was pinned to one core and the load
generator to the other; Redis ran unpinned and competed with both. Load was
200 requests per second, open-loop, for 20 seconds, with the result cache off.
Both configurations ran in the same session.

| Configuration | p50 | p99 (3 runs) | User read p50 / p99 |
|---|---:|---:|---:|
| Artifact features | 3.6 ms | 6.4–9.1 ms | – |
| Online features from Redis | 3.8 ms | 6.4–14.5 ms | 0.31 / 0.54 ms |

The user read adds about 0.2 ms at the median. The two slower p99 runs come
from Redis sharing cores with the API on a two-core machine. In production,
Redis would run on its own host.

## Running it in Kubernetes

The component in `deploy/k8s/online-features` adds the store to a Kubernetes
deployment ([ADR 0031](adr/0031-online-features-in-kubernetes.md)):

| Resource | What it does |
|---|---|
| `StatefulSet` `features-redis` | One Redis 7.4 on a 5 GiB volume, append-only file fsynced every second, `noeviction`, `maxmemory 1gb` in a 2 GiB container, password required |
| `Service` `features-redis` | Headless; the API and writer connect by its DNS name |
| `Deployment` `feature-writer` | One writer from the `jobs` image, following the topic, metrics on 9101 |
| `NetworkPolicy` `features-redis` | Only the API and the writer reach port 6379 |
| API patch | Sets `RANKER_FEATURES_REDIS_URL` from the `ranker-features` secret |

`kubectl apply -k deploy/k8s/with-features` applies it on top of the base;
the object-storage overlay takes it with one `components:` line
([deployment guide](../deploy/k8s/README.md#online-features)).

### Where the first state comes from

On start the writer checks whether the store is empty (it has no reference
instant). If it is, the writer fills it and then replays the topic from its
oldest retained event, even when its consumer group already has committed
offsets; otherwise it skips the fill and resumes from those offsets. Without
the check, a store that lost its volume would resume from the group's offsets
and serve users with no history, silently. The rewind happens once per
partition per process: a partition assigned again after a rebalance keeps its
committed offset, because replaying it again would count events older than
the dedupe window twice.

What fills it depends on where it runs. In Docker Compose it is the latest
offline snapshot (`--bootstrap`). In Kubernetes the offline store lives on the
ingester's volume, but its event files are also in the bucket under
`logs/events/`, shipped for the promotion job. With
`--bootstrap-bucket logs/events/` the writer downloads them into its `/tmp`,
reads them oldest first with duplicates removed, loads them and deletes them
([ADR 0034](adr/0034-fill-the-feature-store-from-the-bucket.md)). The copy
lags the ingester by up to a shipping interval and the ingester's own batch
age, and the replay of the topic that follows covers that gap; the events in
both are dropped by the markers. Without a bucket, the writer starts from the
topic alone, and its retention bounds the history a new store gets.

I checked both on RetailRocket, against a store filled from the snapshot,
with moto as S3 and a file standing in for a topic that keeps seven days
(51,203 events). To make the bucket lag, I removed its last four days of
files, keeping 465 of 475:

| Filled from | Events loaded, then from the topic | Users identical to the snapshot store | Items whose 30-day views differ by over 1% |
|---|---|---:|---:|
| Bucket, then topic | 1,655,435, then 28,394 new and 22,809 already loaded | 17,370 of 17,370 | 0 of 4,174 |
| Topic only | 51,203 | 387 of 17,370 | 4,174 of 4,174 (11 missing) |

With the bucket, every user's history and totals and every item feature equal
the snapshot store's exactly; the largest relative difference in any item
feature was 0. From the topic alone, 98% of users differ from the snapshot
store, and every item's 30-day counters are short. The fill took 67 s
against 59 s from a local snapshot, the difference being the download. A
restart with the same flags skipped the fill and applied none of the topic's
51,203 events again. An integration test runs the same check on a small
store with a real Redis and moto, and unit tests cover the start decision and
the once-only rewind. I have not run the writer against a Kafka cluster in
Kubernetes.

**Compacting the bucket copy.** The ingester writes a file per batch, and in
a live deployment it closes a batch every few seconds, so `logs/events/`
grows by thousands of small files a day and a new store would download all
of them. A daily job, `python -m ranker.offline.compact`, folds them into one
file ([ADR 0036](adr/0036-compacted-event-copy.md)). It downloads the previous
compacted file and the event files modified since that file's watermark,
writes their distinct events, oldest first, with only the eight columns the
writer reads, as one zstd Parquet file, and replaces `logs/compacted/LATEST.json`.
The watermark is the start of the run's listing minus a margin (300 s by
default), so a file still being uploaded during the listing is picked up next
time. With `--compacted logs/compacted/`, the writer downloads that one file
plus the event files modified after the watermark minus the margin; the
overlap is the same events and the writer drops duplicate ids. Each run keeps
the previous compacted file and deletes older ones, so a reader that has just
read the old manifest still finds its file.

On RetailRocket I shipped 465 of the 475 event files, compacted them, then
shipped the last 10, with moto as S3 and the same seven-day topic file:

| Filled from | Files downloaded | Bytes downloaded | Fill and stream |
|---|---:|---:|---:|
| Local snapshot | 0 | 0 | 98.9 s |
| Every event file | 475 | 19.1 MB | 115.7 s |
| Compacted copy, then the files after it | 11 | 6.9 MB | 98.5 s |

The compaction took 7.8 s and wrote 6.6 MB for 1,655,435 events. Both bucket
fills gave stores identical to the snapshot store: all 17,370 users and every
item feature. Against a local moto server the difference is probably mostly
opening and decoding 475 small files; against S3 each file is also a
request. These runs were
slower than the ones above on the same data, so only the times within this
table compare. Unit tests check that a compaction builds on the previous one,
that a reader sees every event once and downloads only the files after the
watermark, and that one older file is kept; an integration test fills a real
Redis from a compaction and later files and compares it with the memory
store.

### Sizing

I loaded the whole RetailRocket snapshot (1,683,829 events, of which 185,455
positive, for 17,370 users and 4,174 items) into an empty Redis 7.0 with the
writer's `--bootstrap` and read `INFO memory`, then deleted the user markers,
then the item markers, reading it after each:

| | Memory |
|---|---:|
| Everything | 280.0 MB |
| Item dedupe markers, one per event | 244.0 MB, 144.9 bytes each |
| User dedupe markers, one per positive event | about 20 MB |
| User histories and totals, item tables | about 15 MB |

Nearly all of the store is dedupe markers, so memory follows the number of
events in the dedupe window, not the number of users or items. With this mix
of events, about 157 bytes per event, a 1 GiB `maxmemory` holds a seven-day
window of about 6.7 million events, roughly 11 events per second sustained. A
busier stream needs more memory, a Redis Cluster, or a shorter
`RANKER_FEATURES_DEDUPE_TTL_S`. The window has to cover the longest
redelivery: one uncommitted batch after a writer restart, or the overlap
between a snapshot and the stream when bootstrapping. A day is enough for the
first. With the earlier single-instance layout (one marker per event,
128.9 bytes, 234.7 MB in all), the append-only file was 131 MB on disk and the
writer process peaked at 422 MB resident during a 69-second load.

`maxmemory` is half the container's memory limit. An append-only file
rewrite forks Redis, and every page written during the rewrite is copied, so
in the worst case the pod holds the data twice. A test fails if a manifest
change sets `maxmemory` above half the limit.

### When the store is full or restarts

Under `noeviction`, Redis refuses writes once `maxmemory` is reached. Each
update of an event is one Lua script, and Redis refuses a script at its first
write, so an update is applied whole or not at all. The writer raises on the refused
batch without committing its offsets and exits; Kubernetes restarts it, and
it fails again until memory is raised. Features stop moving but serving is
unaffected, exactly as when the writer is down. An integration test fills a
real Redis under `noeviction`, checks that the writes are refused, raises the
limit, replays every event and checks that only the refused ones apply and
that features and histories equal a clean write's. The writer reports
`used_memory` and `maxmemory` at each heartbeat, and `FeatureStoreMemoryHigh`
warns at 85%, before the writer stops
([Monitoring](monitoring.md#alert-rules)).

To check recovery from a killed Redis pod, with the earlier single-instance
layout, I loaded the snapshot into two stores. One loaded cleanly. For the other, I sent `SIGKILL` to Redis 35
seconds into the load, restarted it from its append-only file (0.93 s; 810,447
events had survived), and ran the load again: it applied the remaining
873,382 events and skipped the rest as duplicates. A fingerprint over every
key except the heartbeat (the histories, totals, item tables and the full set
of dedupe markers) was identical for both stores. Restarting the full 235 MB
store took 2.5 s, during which the readiness probe keeps the pod out of the
service and the API falls back to artifact features.

The replay above re-reads everything, so it would hide lost writes. The
stream does not: the writer commits offsets once Redis acknowledges a batch,
and never re-reads committed events. So I also counted lost acknowledgements
directly. A script applied the snapshot in batches, recorded every event
Redis acknowledged, killed Redis with `SIGKILL` eight seconds in, right after
an acknowledgement, restarted it and looked up each acknowledged event's
marker. Over four runs, two with `appendfsync everysec` and two with
`always`, 0 of 180,000 to 212,000 acknowledged events were missing. Redis
writes the append-only file before it replies, and a killed process leaves
what it wrote in the kernel's page cache, so a pod kill loses nothing. A node
crash or power loss can lose what was not yet fsynced: up to about a second
with `everysec`, events the writer has committed and will not replay, so
their counts and histories stay short. `appendfsync always` closes that gap;
loading the snapshot took 73.3 s with it against 70.0 s with `everysec` on
this machine's local disk. I kept `everysec`: the store is derived data, the
loss needs a node crash and is a second of events, and on network volumes,
which I have not measured, `always` would cost more.

## Redis Cluster

One Redis holds everything, and memory follows the event rate. Past what one
instance holds, the store has to spread over several. Redis Cluster does that
by hashing each key to one of 16,384 slots owned by different nodes, with
one rule that mattered here: a Lua script may only touch keys in one slot.
The original script touched the event's marker, the user's keys and nine
global item tables, which hash to slots all over the cluster.

**The layout.** User keys carry the user as a hash tag, `{u:<user>}`, so a
user's history, totals and markers share a slot. Item tables are split into
shards by `crc32(item)`, each shard a tag of its own, `{i<k>}`, holding that
shard's nine tables, `first_seen`, `newest` and markers. An event became two
scripts, one per slot, each with its own marker, as described in
[the layout](#the-redis-layout). The same layout runs on one instance, so
there is one code path; `RANKER_FEATURES_REDIS_CLUSTER=true` only picks the
cluster client, which routes each command to the node that owns its slot.
The shard count is written to the store when it is made, and readers take it
from there, so a reader cannot use a different count from the writer.

Scripts are loaded on every node with `SCRIPT LOAD` and run with `EVALSHA`,
because the cluster client's pipeline does not load them; I found that by
running against a real cluster. A node that restarts forgets its scripts, so
a write that gets `NOSCRIPT` loads them again and retries once.
`memory_use` reports the primary closest to its limit, so
`FeatureStoreMemoryHigh` warns before any node fills.

**How many shards.** Each shard is one slot, so the shard count decides how
evenly item data and markers spread over the nodes. Demand is skewed: a few
items carry many events. I computed each node's share of RetailRocket events
for equal slot ranges, as `redis-cli --cluster create` assigns them, and then
measured on a three-node cluster:

| Shards | 3 nodes: largest share against the mean | 6 nodes | Measured on 3 nodes (MB per node) |
|---:|---:|---:|---|
| 16 | 1.30 | 1.95 (one node empty) | 123.5, 135.4, 66.4 |
| 64 | 1.18 | 1.68 | |
| 256 | 1.12 | 1.15 | 120.6, 103.0, 110.3 |

The measured split matches the computed one. I chose 256: the cost is a
bulk item read of 2,560 hashes instead of 9, which adds 25 to 45 ms to a
read that runs every 30 seconds, off the request path.

**Measured** on the RetailRocket snapshot, loaded with `--bootstrap` into
Redis 7.0 without persistence, with the three cluster nodes on the same
two-core machine:

| Store | Memory | Load | Bulk item read, p50 | User read, p50 / p99 |
|---|---:|---:|---:|---:|
| Earlier layout, one instance | 234.6 MB | 60.6 s | 213 ms | 0.12 / 0.19 ms |
| Sharded, 16 shards, one instance | 279.7 MB | 62.8 s | 212 ms | 0.13 / 0.26 ms |
| Sharded, 256 shards, one instance | 280.0 MB | 56.2 s | 237 ms | 0.12 / 0.19 ms |
| Sharded, 16 shards, 3-node cluster | 318.5 MB | 64.8 s | 206 ms | 0.15 / 0.24 ms |
| Sharded, 256 shards, 3-node cluster | 327.2 MB | 63.6 s | 251 ms | 0.17 / 0.34 ms |

User reads are over 2,000 users with history, bulk reads over 15 reads.
The sharded layout costs 19% more memory on one instance: 20 MB of markers
for the user updates of the 185,455 positive events, and longer item marker
keys (144.9 bytes each against 128.9). A cluster adds 39 to 47 MB more,
most likely the per-key slot bookkeeping of cluster mode; I did not break it
down. Load time is set by the single Python
writer, so it barely moves; with all nodes on one machine these numbers show
that the cluster works and what the layout costs, not how far it scales.

Integration tests run the same checks against a single Redis and a
three-node cluster: shuffled writes give exactly the features and histories
of in-order writes to the memory store, redeliveries apply nothing, the
reference is set once, scripts lost by the servers are reloaded, every
primary holds item shards, and a store of the earlier layout is refused.

**Upgrading.** A store written by the earlier layout has a reference but no
shard count. Readers and the writer refuse it with `StoreLayoutError`, and
serving falls back to artifact features. To move, set a new
`RANKER_FEATURES_PREFIX` on the writer and the API: the writer finds an empty
store and replays the topic, or bootstraps from a snapshot, then delete the
old prefix's keys.

**Alternatives I rejected.**

- **Client-side sharding over independent instances.** The client would
  choose the instance, which works without Redis Cluster, but every client
  needs the same instance list, and moving data when an instance is added
  is mine to write. Cluster does both.
- **A proxy (twemproxy, Envoy).** Proxies route single-key commands but do
  not run multi-key Lua scripts.
- **One key per item instead of shard hashes.** It spreads perfectly, but
  the bulk read would fetch tens of thousands of keys, and finding them needs
  a scan.
- **No user marker, making the user update idempotent instead.** Adding to
  the sorted set and raising `last` are idempotent; incrementing `total` is
  not.

### Failover and moving slots

A cluster in production has a replica per primary, so that a primary that
dies is replaced, and moves slots when nodes are added or removed. I tested
both while the writer runs, on three primaries with a replica each and a 2 s
node timeout (`make redis-cluster-ha`), and found two problems.

**The writer stopped on the first error of a failover.** Until a replica takes
over, calls to the dead primary's slots fail. The redis-py cluster client
retries a few times inside one call; with a 1 s node timeout that was enough,
but with 5 s, two calls in a row raised `ConnectionError` to the writer,
which exits on any error. In Kubernetes that means a restart, with back-off
growing to five minutes if it repeats. Now the writer retries a store call
that fails with a connection, timeout or cluster error, with back-off from
0.1 s to 5 s, for up to `RANKER_FEATURES_RETRY_S` (120 s), and only then
exits. Every update is idempotent through its marker, so repeating a batch
that was partly applied is safe. The writer's Redis client also has a socket
timeout, `RANKER_FEATURES_WRITE_TIMEOUT_S` (5 s); before, a primary that
stopped answering without closing its connections left the writer waiting
for good.

**A failover loses writes the old primary acknowledged.** Replication is
asynchronous: a primary replies before its replica has the write. If it dies
then, the replica takes over without it, and the writer has committed the
offsets and will not read those events again. To show it,
`scripts/failover_loss.py` stops a replica's process (`SIGSTOP`), keeps
writing to its primary, shuts the primary down and lets the replica take
over. Over 60,000 events, about 15 MB of replication stream was unsent each
time:

| Run | Users wrong | Items wrong |
|---|---:|---:|
| Without replay, twice | 138 of 400 | 1,064 of 3,000 |
| With replay, twice | 0 | 0 |

The writer now notices a replaced primary and replays the recent stream.
Every primary has a replication ID, and a replica that is promoted, or a
primary that restarts, gets a new one. At each heartbeat (10 s), and straight
after any call it had to retry, the writer reads the IDs of all primaries;
one it has not seen before makes it rewind the source by
`RANKER_FEATURES_REWIND_S` (900 s) and apply those events again. Events the
new primary has are dropped by their markers; the lost ones are applied. On
Kafka the rewind looks up each partition's offset for that time and seeks to
it. In the runs above the replay re-read about 45,000 events and applied
about 8,000 again, and the writer finished 11 s after the failure against
6 s without it. The 900 s window has to cover the replication lag at the
failure plus the time until the writer checks; with a primary that is cut
off rather than dead, it keeps taking writes for up to the node timeout
before the others replace it, which the window covers too. A new primary
added to the cluster also has an unseen ID and causes one harmless replay.

I chose replication IDs because they change exactly when data may be gone.
I rejected:

- **`WAIT` after each batch**, which blocks until replicas have the writes.
  It counts the writes of the connection it is sent on, and the cluster
  client spreads a pipeline over pooled connections per node, so it would
  need a client of my own that sends each node's commands and the `WAIT` on
  one connection, and handles redirects, which the cluster client does now.
  It also adds a round trip to every batch.
- **Watching `cluster_current_epoch`.** It changes on failovers but also on
  slot moves, so every rebalance would cause a replay.
- **`min-replicas-to-write`.** It refuses writes when no replica is connected,
  but a connected replica can still be behind, which is the case above.

**Moving slots needed no change.** While the writer ran, a test moved 400
slots, with their keys, from one primary to another the way `redis-cli
--cluster reshard` does: `IMPORTING` and `MIGRATING`, `MIGRATE` of each
slot's keys, then `SETSLOT NODE`. The client follows the `ASK` and `MOVED`
redirects, and retries the scripts that get `TRYAGAIN` because their slot is
half moved, inside the pipeline. The store matched, with no retries and no
replays, and the slowest batch took at most 0.18 s in two runs.

**The tests.** `tests/integration/test_redis_cluster_ha.py` runs when
`RANKER_REDIS_HA_IT` names a node of such a cluster, in CI too. One writes
40,000 events and puts a primary to sleep (`DEBUG SLEEP 6`) a third of the
way in, longer than the node timeout, so its replica takes over; the writer
must finish, replay once, and leave a store equal to the memory store. The
slowest batch took 3.1 to 5.2 s over eight runs; the sleeping primary loses
nothing, because its replica had everything, so this test checks that the
writer rides through and notices, and the script above checks the loss.
The other moves the slots as described, checks the store and moves them
back. Unit tests check the retry, the give-up after `retry_s`, the replay on
a new ID and none when a primary only goes away, and the Kafka rewind.

## Limitations

- **Item aggregates can be 30 seconds old.** That is the refresh interval;
  user aggregates are read per request.
- **The result cache still holds results for 5 minutes.** Lower
  `RANKER_CACHE_TTL_S` if freshness matters more than cache hits.
- **Replay covers a failover, not a lost cluster.** A replay goes back
  `RANKER_FEATURES_REWIND_S`; a primary and its replica lost together, or a
  primary without a replica that restarts empty, lose more than that, and
  only a rebuild under a new prefix recovers. The writer also replays the
  window when a primary is merely added.
- **One Redis pod in Kubernetes.** A node failure takes the store away until
  the pod is rescheduled and its volume reattached; serving falls back to
  artifact features meanwhile. A replica with Sentinel, or a managed Redis,
  would shorten that.
- **The compacted copy is rewritten whole.** Each compaction rewrites every
  event since the start into one file, so its cost grows with history: 7.8 s
  for 1.7 million events here. A long-lived deployment would want it split
  by month. Without the promotion component shipping event files, a new
  store in Kubernetes starts from the topic's retention.
- **No established quality gain.** On synthetic data the gain cannot appear,
  for the reasons above. On RetailRocket the point-in-time ranker scores
  0.336 NDCG@10 against 0.325 frozen, and leads in every split and segment,
  but each pair of intervals overlaps; see [Real-data evaluation](retailrocket.md).
