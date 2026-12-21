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
feat:ref                    reference instant
feat:t:<table>              hash, item -> referenced counter (9 tables)
feat:first_seen             hash, item -> first event time
feat:newest                 time of the newest event applied
feat:heartbeat              wall time of the writer's last poll, every 10 s
feat:u:<user>:h             sorted set of the last 20 positives, score = event time
feat:u:<user>               hash: total, last
feat:seen:<event_id>        dedupe marker, 7-day TTL
```

One Lua script applies an event atomically. It sets the dedupe marker (or
returns if it already exists), lowers `first_seen` and raises `newest` if
needed, adds the
positive to the user's sorted set and trims it to 20, updates `total` and
`last`, and adds each counter delta. Python computes the deltas, so the script
does no floating-point work beyond the additions.

History is a sorted set scored by event time, not a list. A late event lands
in the right place instead of at the head. Members are `event_id␟item_id`, so
ties at the same timestamp order by event id, matching the offline query's
`ORDER BY ts DESC, event_id DESC`.

Because increments commute and redeliveries are dropped by the marker, the
writer can run with at-least-once delivery, and two writers can share a
topic. A redelivery older than the 7-day marker TTL would be counted twice;
that is the window within which the stream must not replay.

### Why Redis, and why a separate instance

The serving process already talks to Redis for the result cache, through the
same async client, timeout and circuit breaker. A user read is two commands in
one pipeline: about 0.3 ms at p50 locally. Item aggregates are read in bulk
off the request path; for the 400-item synthetic catalog a full read takes
about 21 ms.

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
It commits source offsets only after a batch is written. After every poll,
with or without messages, it writes a heartbeat at most every 10 seconds, so
serving can tell a dead writer from a quiet stream
([Monitoring](monitoring.md#freshness)).

With `--bootstrap`, it first loads every event in the latest snapshot, oldest
first, which also sets the reference instant. The stream then repeats events
the snapshot already contained, and the dedupe markers drop them. After
bootstrapping the synthetic snapshot, replaying the full event file applied 0
of 62,925 events; CI checks the same thing on every run.

Locally it writes about 12,000 events per second to a Redis on the same
machine: 62,925 events in 5.1 seconds, using 9.6 MB of Redis memory.

With `--metrics-port`, it serves Prometheus metrics: events by result
(`ranker_feature_writer_events_total`) and click-through and conversion per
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

In Docker Compose the writer bootstraps from the latest offline snapshot. The
offline store is a local Parquet directory that no Kubernetes workload has,
so the writer there starts from the topic instead. On start it checks whether
the store is empty (it has no reference instant). If so, it rewinds every
partition to the oldest retained event, even when its consumer group already
has committed offsets; otherwise it resumes from them. Without this check a
store that lost its volume would resume from the group's offsets and serve
users with no history, silently. The rewind happens once per partition per
process: a partition assigned again after a rebalance keeps its committed
offset, because replaying it again would count events older than the dedupe
window twice. The topic's retention therefore bounds how much history a new
store gets; with a seven-day retention, the 30-day counters start from seven
days of events. Unit tests cover the start decision and the once-only rewind;
I have not run the writer against a Kafka cluster in Kubernetes.

### Sizing

I loaded the whole RetailRocket snapshot (1,683,829 events, 17,370 users,
4,174 items) into an empty Redis 7.0 with the writer's `--bootstrap` and read
`INFO memory`, then deleted every dedupe marker and read it again:

| | Memory |
|---|---:|
| Everything | 234.7 MB |
| Dedupe markers, one per event | 217.0 MB, 128.9 bytes each |
| User histories and totals, item tables | 17.7 MB |

Nearly all of the store is dedupe markers, so memory follows the number of
events in the dedupe window, not the number of users or items. At about
129 bytes per event, a 1 GiB `maxmemory` holds a seven-day window of about
8 million events with this many users, roughly 13 events per second
sustained. A busier stream needs either more memory or a shorter
`RANKER_FEATURES_DEDUPE_TTL_S`. The window has to cover the longest
redelivery: one uncommitted batch after a writer restart, or the overlap
between a snapshot and the stream when bootstrapping. A day is enough for
the first. The append-only file was 131 MB on disk, and the writer process
peaked at 422 MB resident during the 69-second load.

`maxmemory` is half the container's memory limit. An append-only file
rewrite forks Redis, and every page written during the rewrite is copied, so
in the worst case the pod holds the data twice. A test fails if a manifest
change sets `maxmemory` above half the limit.

### When the store is full or restarts

Under `noeviction`, Redis refuses writes once `maxmemory` is reached. Each
event is one Lua script, and Redis refuses a script at its first write, so
an event is applied whole or not at all. The writer raises on the refused
batch without committing its offsets and exits; Kubernetes restarts it, and
it fails again until memory is raised. Features stop moving but serving is
unaffected, exactly as when the writer is down. An integration test fills a
real Redis under `noeviction`, checks that the writes are refused, raises the
limit, replays every event and checks that only the refused ones apply and
that features and histories equal a clean write's. The writer reports
`used_memory` and `maxmemory` at each heartbeat, and `FeatureStoreMemoryHigh`
warns at 85%, before the writer stops
([Monitoring](monitoring.md#alert-rules)).

To check recovery from a killed Redis pod, I loaded the snapshot into two
stores. One loaded cleanly. For the other, I sent `SIGKILL` to Redis 35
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

## Limitations

- **Item aggregates can be 30 seconds old.** That is the refresh interval;
  user aggregates are read per request.
- **The result cache still holds results for 5 minutes.** Lower
  `RANKER_CACHE_TTL_S` if freshness matters more than cache hits.
- **Single Redis instance.** The Lua script touches keys in several hash
  slots, so the store does not run on Redis Cluster as written. Hash tags per
  user would fix the user keys; the item tables would need sharding by item.
- **One Redis pod in Kubernetes.** A node failure takes the store away until
  the pod is rescheduled and its volume reattached; serving falls back to
  artifact features meanwhile. A replica with Sentinel, or a managed Redis,
  would shorten that.
- **No snapshot bootstrap in Kubernetes.** A new store there starts from the
  topic's retention. The ingester's offline store is on its own volume and in
  the bucket, but nothing builds a snapshot from it for the writer.
- **No established quality gain.** On synthetic data the gain cannot appear,
  for the reasons above. On RetailRocket the point-in-time ranker scores
  0.336 NDCG@10 against 0.325 frozen, and leads in every split and segment,
  but each pair of intervals overlaps; see [Real-data evaluation](retailrocket.md).
