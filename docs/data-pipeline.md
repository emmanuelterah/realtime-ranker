# Data pipeline

Everything the models learn from passes through this pipeline: raw events in,
a verified, immutable snapshot out. I built it around three guarantees. No
accepted event is ever lost. Every rejected event is kept with a reason. And
any training run can name the exact bytes it read.

```
events.jsonl ─┐
              ├─► parse + validate ─► dedupe ─► offline store ─► snapshot ─► contracts
Kafka ────────┘          │                     (Parquet, dt=)   (sha256)
                         └─► dead letters (file or <topic>.dlq)
```

## Event schema

The schema in `ranker/common/schemas.py` is the contract between producers,
the pipeline and serving.

```json
{
  "schema_version": 2,
  "event_id": "evt_imp_req_000000_0000_003",
  "event_type": "impression",
  "request_id": "req_000000_0000",
  "position": 3,
  "user_id": "u_000000",
  "item_id": "i_000012",
  "surface": "item_page",
  "model_version": "popularity-0.1.0",
  "context": { "locale": "en-GB", "device": "mobile" },
  "ts": "2026-05-01T17:28:05Z"
}
```

| Rule | Reason |
|---|---|
| `schema_version` is mandatory | Consumers must be able to handle versions `n` and `n-1` during a migration |
| Impressions require `request_id` and `position` | Without them an outcome cannot be joined to what was shown, and position bias cannot be corrected |
| Views, carts and purchases may carry `request_id` | The list the user came from; when it showed the item, the outcome is credited to that impression rather than to the latest one ([Monitoring](monitoring.md#what-is-counted)) |
| Unknown fields are rejected | A misspelled field would otherwise vanish silently |
| Timestamps are normalised to UTC | Naive timestamps are treated as UTC, so every comparison downstream is unambiguous |
| Events are immutable | Corrections are new events; nothing is updated in place |

Event types are `impression`, `view`, `add_to_cart` and `transaction`.

## Ingestion

`python -m ranker.ingestion` runs one of three modes: `file` for a JSONL file,
`kafka` for a topic, and `produce` to replay a file into Kafka.

### Validation

`Validator.parse` turns every payload into either an `Event` or a `Rejection`.
It never raises on bad input. Rejection reasons are stable strings, because
they are metric labels and dead-letter keys:

| Reason | Cause |
|---|---|
| `malformed_json` | Not JSON, not an object, or not valid UTF-8 |
| `missing_schema_version` | No `schema_version` |
| `unsupported_schema_version` | Anything other than 1 or 2 |
| `impression_contract` | An impression without `request_id` or `position` |
| `schema_violation` | Any other model error: wrong type, unknown field, empty id |
| `unknown_item` | The item is not in the catalog (when one is supplied) |

Version 1 events carried `surface` inside `context`. The validator upgrades
them to version 2 on the way in, so nothing downstream ever handles two
shapes.

Duplicates within a run are caught by a bounded LRU of the last million event
ids and counted as `duplicate`. They are dropped rather than dead-lettered:
a duplicate is expected under at-least-once delivery, not an error.

### Delivery guarantee

The runner works in batches. A batch is flushed when it reaches 5,000
messages, when it is five seconds old, or when the source is exhausted. A
flush does three things, strictly in this order:

1. Write accepted events to the offline store.
2. Flush dead letters (append to the file, or wait for Kafka delivery).
3. Commit the source position.

If the process dies between steps 1 and 3, the batch is redelivered. That is
the whole of the at-least-once guarantee. I chose it over exactly-once because
exactly-once in Kafka needs transactions spanning the consumer offsets and the
sink, and the sink here is a file system. Making the sink idempotent is
simpler and achieves the same result.

### Idempotent writes

A batch's file name is derived from the source positions it contains:
`part-<sha1 of sorted positions>.parquet`, where a position is
`file:events.jsonl:42` or `kafka:topic:0:1234`. Files are written to a
temporary name and renamed into place, so a reader never sees a half-written
file. Replaying the same batch after a crash produces the same name and
overwrites the earlier file instead of adding a second copy.

Replays with different batch boundaries do produce overlapping files. Those
duplicates are removed when a snapshot is taken.

### Sources

**File.** Reads non-blank lines and records the line number as the position.
`--start-line` resumes from a given line; there is nothing to commit.

**Kafka.** A `confluent_kafka.Consumer` with auto-commit off and
`auto.offset.reset=earliest`. After a flush it synchronously commits, per
partition, the offset after the highest one in the batch. `--from-beginning`
or `--from-offset N` rewinds each partition the first time the process is
assigned it, which makes a full replay one flag. A partition assigned again
after a rebalance resumes from its committed offset, so a rebalance in the
middle of a replay does not start it over. Broker-reported errors are
logged and skipped. Topics are created explicitly (three partitions) because
brokers commonly disable auto-creation.

Rejected Kafka payloads go to `<topic>.dlq`, keyed by reason. The runner waits
for their delivery before committing offsets, so a rejected event cannot be
lost either.

**Producer.** `produce` replays a file into Kafka keyed by `user_id`, which
keeps each user's events ordered on one partition. `--rate` throttles to a
fixed events-per-second to imitate live traffic.

### Dead letters

Each record holds the reason, a detail string, the source position, the
original payload and the rejection time. After fixing a producer bug, the
positions tell you exactly what to replay.

### Metrics and alerts

With `--metrics-port` (or `RANKER_INGEST_METRICS_PORT`), ingestion serves
Prometheus metrics while it runs. Docker Compose now runs it as a service,
`ingester`, that follows the event topic into `./data/offline` and serves them
on port 9102, and Prometheus scrapes it.

| Metric | What it answers |
|---|---|
| `ranker_ingest_events_total{result}` | How many events were accepted, duplicates, or rejected for each reason |
| `ranker_ingest_lag_seconds` | How long after it happened each accepted event was ingested |
| `ranker_ingest_batches_total`, `ranker_ingest_flush_seconds` | How often batches are written and committed, and how long that takes |
| `ranker_ingest_heartbeat_timestamp_seconds` | When ingestion last polled its source, with or without messages |
| `ranker_ingest_commit_timestamp_seconds` | When it last wrote and committed a batch |
| `ranker_ingest_newest_event_timestamp_seconds` | The event time of the newest event in the offline store |

The heartbeat is set at every poll, so a quiet topic and a dead process look
different, the same reasoning as the feature writer's heartbeat
([Monitoring](monitoring.md#why-a-heartbeat-as-well-as-the-newest-event)).
Three alerts use them, with promtool tests:

| Alert | Fires when | Why that threshold |
|---|---|---|
| `IngestionDown` | no poll for 2 minutes, for 2 minutes | A poll happens at least every second, idle or not |
| `IngestionRejecting` | over 1% of events rejected over 15 minutes, for 15 minutes | Ingesting the synthetic set (62,925 events) and the RetailRocket set (1,683,829) rejected none; any sustained share points at a producer bug |
| `IngestionLagging` | p99 event lag above 60 s over 10 minutes, for 10 minutes | The live-traffic contract; a deliberate replay of old events raises it too |

The features-and-drift dashboard has an ingestion row: events by result, p99
lag, p99 flush time and the time since the last poll.

**Checked live.** I ingested 30,927 lines of synthetic events whose timestamps
were rewritten to be 0.5 to 20 seconds old on arrival, fed at about 205 lines a
second, with 2% malformed lines and 1% duplicates mixed in, while a local
Prometheus scraped the endpoint with the alert rules loaded. All four
dashboard queries returned data: about 199 accepted, 3.2 malformed and 2.2
duplicate events per second, a p99 lag of 29 s, a p99 flush of 0.05 s, and 3
seconds since the last poll. `IngestionRejecting` went pending, as it should
for a 1.6% share, and the other two stayed quiet. Their firing paths are in
the promtool tests rather than the live run, which was shorter than their
waiting periods.

## Offline store

```
data/offline/events/dt=2026-05-04/part-<batch_id>.parquet
```

Events are partitioned by UTC date in hive layout, so DuckDB, pyarrow and
Spark all read the store without configuration. Each row keeps the event
fields plus `_source` (its position) and `_ingested_at`. Files use zstd
compression.

One batch spanning several days writes one file per day. With small batches
this produces many small files; the synthetic dataset yields about 400 files
for 63,000 events. That is fine at this scale. At real-data scale I would add
a compaction step that rewrites each day as a single file.

In Kubernetes the ingester writes the store to a persistent volume, and a
sidecar copies each event file to the bucket under `logs/events/` once it is
renamed into place, keyed by its path, for the scheduled promotion job
([Canaries and A/B tests](experiments.md#running-it-on-a-schedule-in-kubernetes)).
A file is written as a hidden temporary and renamed, so the sidecar never
uploads half of one. Files are immutable once written, so shipping each once
is enough.

## Snapshots

Training never reads the live store. It reads a snapshot.

`python -m ranker.offline.snapshot` runs one DuckDB query over the store:
keep one row per `event_id` (the one with the lowest `_source`, so the choice
is deterministic), drop the lineage columns, and sort by `(ts, event_id)`. The
result is cast to a fixed Arrow schema, its chunks are combined, and it is
written as one Parquet file with a fixed row-group size. That normalisation
matters: without it the bytes would depend on how DuckDB happened to batch
its output, and the hash would change between runs on identical data.

The file's SHA-256 is the snapshot's identity; its first 16 hex characters
name the directory.

```
data/offline/snapshots/72ec17199eae1dcc/events.parquet
data/offline/snapshots/72ec17199eae1dcc/manifest.json
data/offline/snapshots/LATEST
```

The manifest records the hash, row count, duplicates dropped, time range,
counts per event type, distinct users and items, and the pyarrow and DuckDB
versions. `verify_snapshot` recomputes the hash before any training run and
refuses to continue on a mismatch.

I verified the determinism directly: two independent ingestions of the same
file give the same snapshot id, and so do ingestions with batch sizes of 2
and 100.

## Data contracts

`python -m ranker.ingestion.contracts` measures a snapshot against these rules
and exits with status 1 if a blocking one fails:

| Contract | Threshold | Blocking |
|---|---|---|
| Impressions with a null or empty `request_id` | 0 | yes |
| Duplicate rate (dropped / total) | < 0.1% | yes |
| Rows not at the current schema version | 0 | yes |
| Impressions referencing a catalog item | > 99% | yes, when a catalog is given |
| Days in the range with no events | 0 | warning |
| Interacted (user, item) pairs never shown | < 50% | warning |

Event lag (ingestion time minus event time) is a property of live traffic, so
it is exported as `ranker_ingest_lag_seconds` during ingestion rather than
checked on a historical snapshot.

## Datasets

**Synthetic** (`python -m ranker.data.synthetic`). Users have a home category,
surface, locale and device. Each request produces a slate of 8–12 impressions
with one target item, 70% of the time from the user's home category and
always Zipf-weighted, then a view of the target and occasional add-to-cart and
transaction events after realistic delays. The window ends at a fixed date,
so the same arguments produce byte-identical output on any day.

**RetailRocket** (`python -m ranker.data.retailrocket`). Converts the public
e-commerce dataset. RetailRocket has views, add-to-carts and transactions but
no impressions, so the converter synthesizes a 9-item slate around every
view, with the viewed item at a random position. Distractors are drawn in
proportion to popularity before the view, never after it. By default the
converter also collapses repeat views, drops visitors with more than 1,000
events and keeps a 5/20 k-core, which leaves 185,455 events over 17,370
visitors and 4,174 items. Metrics that depend on impressions, such as
re-ranking NDCG, are approximations on this dataset. Rows are sorted before
anything else happens, so the output depends only on the input and the seed.
[Real-data evaluation](retailrocket.md) explains each choice and the
results.

## Commands

```bash
make data         # synthetic events
make ingest       # file -> store (resets the store first)
make snapshot     # store -> snapshot
make contracts    # contracts on the latest snapshot
make pipeline     # all of the above plus baseline evaluation

make retailrocket-fetch   # RetailRocket CSVs, SHA-256 verified
make retailrocket-data    # filtered subset -> data/retailrocket/events.jsonl + catalog.json
make retailrocket-ingest  # ingest, snapshot, contracts -> data/retailrocket/offline

docker compose up -d redpanda
make kafka-produce && make kafka-ingest
make test-kafka   # at-least-once and replay against a real broker
```
