# Design

This document describes what I built, why it is shaped the way it is, and how
the parts depend on each other. The component guides go deeper on each area;
the decision records explain individual choices and the alternatives I
rejected. Everything described as built here exists in the repository and is
covered by tests. The last section lists what I have designed but not yet
built.

## 1. The problem

A recommendation service answers one question many times a second: given this
user, on this surface, right now, which items should appear and in what order?

The answer has to be fast, because ranking sits on the critical path of a page
render. It has to be available, because an empty feed is worse than a mediocre
one. And it has to improve over time from what users actually do, which means
the service must log what it showed, the system must join those logs to
outcomes correctly, and a new model must be shown to be better before it
replaces the old one.

The hard parts are rarely the model:

- **Leakage.** A feature or label computed with information from after the
  moment of prediction makes offline metrics look excellent and online results
  disappoint. It never raises an error.
- **Silent degradation.** When a cache, index or model fails, a well-meaning
  fallback can hide the failure. Without explicit reporting, a service can run
  degraded for weeks.
- **Irreproducible metrics.** If "the training data" means whatever is in a
  table today, last month's evaluation can never be checked.
- **Tail latency.** Averages hide the requests that time out. Budgets have to
  be set and measured at the 99th percentile, with the measurement method
  stated.

I organised the system so that each of these has a specific mechanism that
addresses it, and a test that fails if the mechanism breaks.

## 2. Requirements

### Functional

| Requirement | How it is met |
|---|---|
| Rank items for a user and context | `POST /v1/recommend`; two-tower retrieval re-ordered by a LambdaMART ranker for users with history, popularity otherwise |
| Use what the user did a moment ago | An online feature store in Redis, written from the event stream; serving reads the user per request and item aggregates every 30 s |
| Never return an error when a degraded answer is possible | Fallback ladder in the pipeline; global popularity as the last rung |
| Report every degradation | `fallback_reason` in the body, `X-Fallback` header, `ranker_fallback_total{reason}` |
| Log every response for offline analysis | One JSON line per request with a hashed user id, items and scores, and stage timings |
| Ingest impressions and interactions | File and Kafka sources, at-least-once, replayable from an offset |
| Validate events at the edge | Schema version `n` and `n-1`, impression contract, catalog check, dead letters |
| Train only on reproducible data | Content-addressed snapshots, verified before use |
| Evaluate without leakage | ASOF label attribution, time-based splits, a single point-in-time entry point for training data |
| Promote only measurably better models | Gates in config; the evaluation exits non-zero when one fails |

### Non-functional

| Property | Target | Status |
|---|---|---|
| Latency | p99 < 50 ms per request; < 20 ms in the measured setup | 11–14 ms p99 with retrieval and ranker at 200 RPS on one core |
| Degradation | Redis down must not raise latency or errors | Breaker opens after 5 failures; 0 errors, p99 8.4 ms |
| Determinism | Same snapshot and config give the same report | `--check` runs evaluation twice and compares |
| Serving footprint | No training libraries in the image | Enforced by package boundaries and a separate dependency group |

## 3. Architecture

```
                         ┌───────────────────────────────────────────────┐
 client ── POST ────────►│ ObserveMiddleware                              │
 /v1/recommend           │   request id · timing · 429 above max_inflight │
                         └──────────────────────┬────────────────────────┘
                                                ▼
                         ┌───────────────────────────────────────────────┐
                         │ recommend handler                              │
                         │   result cache (memory or Redis + breaker)     │
                         │   deadline check                               │
                         │   online user features (feature store)         │
                         │   RankingPipeline ─┬─ Retriever (two-tower)    │
                         │                    │    user tower (NumPy)     │
                         │                    │    HNSW index (faiss)     │
                         │                    ├─ Ranker (LambdaMART)      │
                         │                    │    features, calibration  │
                         │                    └─ PopularityStore          │
                         │   item features, refreshed every 30 s          │
                         │   request log (queued, background writer)      │
                         └───────────────────────────────────────────────┘

 events.jsonl ─┐
               ├─► validate ─► dedupe ─► offline store ─► snapshot ─┬─► contracts
 Kafka ────────┤      │                  (Parquet, dt=)   (sha256)   │
               │      └─► dead letters                               ├─► labels + splits ─► evaluation ─► gates
               │                                                     ├─► training ─► retrieval + ranker artifacts ─► serving
               │                                                     └─► bootstrap ─┐
               └─► feature writer (validate, dedupe by event id) ───────────────────┴─► Redis feature store ─► serving
```

The online path and the offline path share three things: the event schema
(`ranker.common.schemas`), the ranker's feature definitions
(`ranker.ranking.features`), and what the offline side produces for serving,
namely the artifacts and the feature store bootstrap. Everything else is separate code with separate dependencies.

### Package boundaries

| Package | Role | Heavy dependencies |
|---|---|---|
| `ranker.common` | Schemas, settings, logging, metrics | none |
| `ranker.serving` | API, middleware, pipeline, cache, popularity store | FastAPI, redis |
| `ranker.retrieval` | User-tower inference, HNSW search, artifact loading | NumPy, faiss |
| `ranker.ranking` | Ranker features, feature state, artifact loading and scoring | NumPy, LightGBM |
| `ranker.online` | Online feature store: event updates, memory and Redis backends | NumPy, redis |
| `ranker.ingestion` | Validation, sources, runner, dead letters, contracts, the feature writer | confluent-kafka, DuckDB |
| `ranker.offline` | Parquet store, snapshots | pyarrow, DuckDB |
| `ranker.training` | Labels, splits, models, evaluation, artifact building | PyTorch, LightGBM, scikit-learn, DuckDB |

Serving never imports `ingestion`, `offline` or `training`. That boundary is
what lets the Docker image install only the core dependencies and keeps
PyTorch out of production. The training code produces artifacts on disk; the
serving code reads them. A NumPy port of the user tower, checked against the
PyTorch original at build time, is what makes this possible for the
two-tower model.

## 4. Request lifecycle

1. **Middleware.** Assigns a request id (the client's, if it matches a safe
   pattern), records the arrival time, and rejects the request with `429` if
   more than `max_inflight` recommend calls are already running.
2. **Cache lookup.** The key covers user, surface, locale, `k`, exclusions and
   model version, so promoting a model invalidates every entry at once.
3. **Deadline check.** If the 50 ms budget, measured from arrival, is already
   spent, the handler skips ranking and serves global popularity with
   `deadline_exceeded`. This is the cheapest way to shed work under load.
4. **Online features.** If the feature store is enabled, the handler reads
   the user's current history and aggregates with a 5 ms timeout. Without
   them, the artifacts' copies are used.
5. **Pipeline.** For a user with history, the retriever embeds the
   history and context and searches the HNSW index for 100 candidates.
   Exclusions apply after retrieval. If at least 15 ms of the budget is
   left, the LambdaMART ranker re-orders the candidates and returns calibrated
   probabilities; otherwise, or if it raises, retrieval order is served with
   `ranker_skipped` or `ranker_error`. A short list is topped up from
   popularity. A user without history gets contextual popularity with
   `no_history`. A retrieval exception gets popularity with `retrieval_error`.
6. **Cache write.** Only non-emergency results are cached, so a transient
   failure does not persist for the cache TTL.
7. **Log and respond.** The request log line is queued for a background
   thread, so disk or pipe latency never lands on the request.

The [serving guide](serving.md) covers each step, including the fallback
reasons and the latency methodology.

## 5. Data lifecycle

1. **Capture.** Impressions carry `request_id` and `position`; interactions
   carry user, item, type and time. Both carry `schema_version`.
2. **Ingest.** Each payload becomes an `Event` or a `Rejection` with a stable
   reason code. Accepted events are deduplicated and written to date
   partitions; rejected ones go to a dead-letter sink. Source offsets are
   committed only after both writes succeed.
3. **Snapshot.** The store is deduplicated, sorted and written as one Parquet
   file whose SHA-256 becomes its identity. Training refuses a snapshot whose
   bytes no longer match its manifest.
4. **Check contracts.** Null rates, duplicates, catalog completeness and gaps
   are measured on the snapshot; blocking failures stop the pipeline.
5. **Label and split.** Outcomes are credited to the impression of the list
   they name, or else to the latest earlier impression, within 24 hours.
   Impressions too young to have a settled label are dropped. Data is split by
   time, with a hashed set of users held out of training.
6. **Evaluate and gate.** Every model is fitted only on events before the
   split boundary and scored on the requests after it. Promotion gates compare
   models on a named metric and fail the run if a required lift is missing.
7. **Build and serve.** The two-tower model is trained on the whole snapshot,
   exported, checked for parity, written with per-file checksums, and loaded
   by the API. The ranker is then trained on the same snapshot, bound to that
   retrieval version, checked for an exact reload, and loaded alongside it.
8. **Keep features current.** The feature writer loads the same snapshot into
   the online store, then follows the event stream, so serving sees each
   event within seconds instead of at the next build.
9. **Measure outcomes.** The writer also counts, per model version, how many
   served lists were clicked and converted, with the same attribution rule as
   the labels in step 5. An offline report joins impressions to the request
   log for the served version and intervals clustered by user
   ([Monitoring](monitoring.md#outcomes)).
10. **Test new models on users.** A canary serves pinned candidate versions to
    a hashed share of users on every replica, and an A/B analysis judges it
    against a plan written before it started, once or at every look, with a
    job that promotes or stops it
    ([Canaries and A/B tests](experiments.md)).

The [data pipeline guide](data-pipeline.md) and the
[evaluation guide](evaluation.md) cover steps 1–6; the
[retrieval](retrieval.md) and [ranking](ranking.md) guides cover step 7.
Steps 2–6 also run on a public e-commerce log, described in
[Real-data evaluation](retailrocket.md).

## 6. Domain model

| Entity | Meaning | Key fields |
|---|---|---|
| Impression | An item was shown to a user in a response | `request_id`, `position`, `user_id`, `item_id`, `surface`, `ts` |
| Interaction | A user acted on an item: view, add to cart, transaction | `user_id`, `item_id`, `event_type`, `ts` |
| Request | One API call | `request_id`, `user_id`, context, `model_version` |
| Label | The graded outcome of one impression | 0 none, 1 view, 2 add to cart, 3 transaction |
| Candidate | An item proposed by retrieval, with a score and source | `item_id`, `score`, `source`, `tier` |
| Snapshot | A frozen, deduplicated copy of the event store | `snapshot_id` = first 16 hex characters of its SHA-256 |
| Artifact | A trained model in serving form | version, files, checksums |

An impression that received no interaction is not a negative in the
popularity signal and is not treated as a hard negative in retrieval training.
Being shown and ignored says as much about position and layout as about the
item.

## 7. Key decisions

Each of these has a decision record with the context, the alternatives and
the consequences.

| Decision | Record |
|---|---|
| Popularity as the first model and the permanent fallback | [ADR 0001](adr/0001-popularity-baseline-and-fallback.md) |
| FastAPI with pure ASGI middleware | [ADR 0002](adr/0002-fastapi-and-asgi-middleware.md) |
| A fail-open result cache behind a circuit breaker | [ADR 0003](adr/0003-fail-open-cache-with-circuit-breaker.md) |
| At-least-once ingestion with idempotent writes | [ADR 0004](adr/0004-at-least-once-ingestion.md) |
| Parquet and DuckDB for the offline store | [ADR 0005](adr/0005-parquet-and-duckdb-offline-store.md) |
| Content-addressed snapshots | [ADR 0006](adr/0006-content-addressed-snapshots.md) |
| Time-based splits and a cold-start holdout | [ADR 0007](adr/0007-time-based-splits.md) |
| Two-tower retrieval with PyTorch training and NumPy serving | [ADR 0008](adr/0008-two-tower-pytorch-numpy.md) |
| faiss HNSW for nearest-neighbour search | [ADR 0009](adr/0009-faiss-hnsw.md) |
| Promotion gates in configuration | [ADR 0010](adr/0010-promotion-gates.md) |
| Request logging off the request path | [ADR 0011](adr/0011-queued-request-logging.md) |
| A calibrated LambdaMART ranker over retrieval candidates | [ADR 0012](adr/0012-lambdamart-ranker.md) |
| An online feature store in Redis with reference-time counters | [ADR 0013](adr/0013-online-feature-store.md) |
| Real-data evaluation on a filtered RetailRocket subset with synthesized slates | [ADR 0014](adr/0014-retailrocket-subset-and-synthetic-slates.md) |
| Tuning on the RetailRocket validation split with a selection rule fixed in advance | [ADR 0015](adr/0015-tuning-on-the-retailrocket-validation-split.md) |
| The ranker re-orders ALS candidates on RetailRocket, until the stronger two-tower model reversed it | [ADR 0016](adr/0016-ranker-over-als-candidates.md) |
| ALS candidates in serving, chosen per deployment with a load-time fallback | [ADR 0017](adr/0017-als-candidates-in-serving.md) |
| Category diversity as a greedy decay on calibrated probabilities | [ADR 0018](adr/0018-category-diversity.md) |
| Freshness timestamps and in-process PSI drift with alert rules | [ADR 0019](adr/0019-freshness-and-drift-monitoring.md) |
| Hot reload by polling, with a settle period, checks and one-assignment swaps | [ADR 0020](adr/0020-hot-reload.md) |
| Shadow trials that gate a reloaded model on live traffic | [ADR 0021](adr/0021-shadow-trials.md) |
| Probation with automatic rollback, judged on request outcomes and event-loop lag | [ADR 0022](adr/0022-probation-and-rollback.md) |
| Artifacts from object storage, content-addressed, pulled by a sidecar | [ADR 0023](adr/0023-artifacts-from-object-storage.md) |
| Grafana dashboards generated from code and provisioned read-only | [ADR 0024](adr/0024-dashboards-as-code.md) |
| Outcome monitoring: last-touch counts in the feature writer and a report joined to the request log | [ADR 0025](adr/0025-outcome-monitoring.md) |
| Canaries by hashed user, synced as a spec file, judged by a fixed-horizon plan | [ADR 0026](adr/0026-canaries-and-ab-tests.md) |
| Outcomes credited to the list a click names, last-touch otherwise | [ADR 0027](adr/0027-click-attribution-by-list.md) |
| Sequential plans with a confidence sequence, and a promotion job | [ADR 0028](adr/0028-sequential-plans-and-promotion-job.md) |
| Concurrent experiments in layers, with serving parameters | [ADR 0029](adr/0029-experiment-layers.md) |
| Position-weighted, item-space history in the user tower | [ADR 0030](adr/0030-user-tower-options.md) |
| The online feature store in Kubernetes: one persistent Redis, one writer, replay into an empty store | [ADR 0031](adr/0031-online-features-in-kubernetes.md) |
| Scheduled promotion: request-log segments and event files shipped to the bucket, judged by a CronJob | [ADR 0032](adr/0032-scheduled-promotion.md) |
| A feature-store layout for Redis Cluster: hash-tagged users, item shards, two scripts per event | [ADR 0033](adr/0033-redis-cluster-layout.md) |
| Fill an empty feature store from the event files in the bucket, and only an empty one | [ADR 0034](adr/0034-fill-the-feature-store-from-the-bucket.md) |
| Attention over history and property tokens: built, measured, not adopted | [ADR 0035](adr/0035-attention-and-property-tokens.md) |
| ALS factors as item-tower inputs and several vectors per user: built, measured, not adopted | [ADR 0039](adr/0039-als-inputs-and-interest-vectors.md) |
| A compacted copy of the shipped event files, by watermark | [ADR 0036](adr/0036-compacted-event-copy.md) |
| Sidecar metrics in Kubernetes scraped by port name, with a PodMonitor for the Operator | [ADR 0037](adr/0037-scraping-sidecars-in-kubernetes.md) |
| The feature writer retries through a failover and replays the stream when a primary is replaced | [ADR 0038](adr/0038-feature-writer-through-failover.md) |

## 8. Testing

| Layer | What it guarantees | Location |
|---|---|---|
| Unit | Metric formulas, calibration error, breaker transitions, validation codes, ALS solves, ranker features, ranker training determinism, artifact checksums and version binding, online store arithmetic, ordering, dedupe and history, the feature writer, the RetailRocket subset filter and past-only slate distractors | `tests/unit` |
| Integration | The API contract, fallback reporting, 429 shedding, deadlines, retrieval and ranker serving, a corrupt ranker, online features for new users, an unreachable feature store, the end-to-end data pipeline | `tests/integration` |
| Redis | Shuffled writes to a real Redis equal in-order writes to the memory store; redeliveries apply once | `tests/integration/test_redis_features.py` (needs Redis) |
| Point in time | No fit or feature state sees an event at or after its cutoff; labels and request history never use the future; ranker training labels settle before the cutoff and its candidates and features predate its requests; replayed features exclude the request's own time; held-out users never reach training | `tests/leakage` |
| Parity | The NumPy user tower matches PyTorch within 1e-5; the serving ranker orders and scores exactly as the artifact does offline; online features and history equal offline ones at each request | `tests/unit/test_two_tower.py`, `tests/unit/test_pipeline_ranker.py`, `tests/leakage/test_feature_parity.py`, and again at every artifact build |
| Reproducibility | Same input, same snapshot hash; same snapshot and config, same report | `tests/integration/test_data_pipeline.py`, `evaluate --check` |
| Kafka | Produce, consume, resume and replay against a real broker without loss or duplicates | `tests/integration/test_kafka.py` (needs Redpanda) |
| Load | p50, p95 and p99 at a fixed arrival rate | `scripts/loadtest.py` |

## 9. Security and privacy

- Request logs carry a salted SHA-256 of the user id, never the id itself.
  The salt comes from a secret (`RANKER_LOG_USER_SALT`).
- Client-supplied request ids are accepted only if they match
  `[A-Za-z0-9._:-]{1,128}`; anything else is replaced, so a header cannot
  inject content into logs.
- The container runs as a non-root user with a read-only root filesystem and
  all Linux capabilities dropped.
- Artifacts are verified by checksum before they are loaded, which also
  protects against a truncated or tampered file.

## 10. Not built yet

These parts are designed but not implemented. The serving pipeline and the
evaluation harness were shaped so each can be added without changing the API.

| Piece | Purpose |
|---|---|
| A stronger two-tower model | It is level with ALS on RetailRocket Recall@100, short of the 10% lead the gate asks for. Attention over history, hashed property tokens ([ADR 0035](adr/0035-attention-and-property-tokens.md)), ALS item factors as inputs and several vectors per user ([ADR 0039](adr/0039-als-inputs-and-interest-vectors.md)) were built; four interest vectors retrieved better on test but did not improve the ranker. Not tried: the ALS fold-in of the history as a user-tower input, training the retriever on what the ranker misses, and a dataset with more new items, where property tokens could carry them |
