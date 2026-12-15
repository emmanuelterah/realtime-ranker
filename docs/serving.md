# Serving

The serving layer turns a request into a ranked list within a fixed budget,
and it says plainly when the answer is degraded. This guide covers the API
contract, the pipeline and its fallback ladder, caching, deadlines, load
shedding, logging, and how I measured latency.

## API

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/v1/recommend` | Ranked recommendations |
| `GET` | `/v1/model` | Versions of the serving model and the popularity, retrieval and ranker artifacts |
| `GET` | `/healthz` | Liveness: `200` whenever the process can answer HTTP |
| `GET` | `/readyz` | Readiness: `503` until a popularity artifact is loaded |
| `GET` | `/metrics` | Prometheus exposition |

### Request

```json
{
  "user_id": "u_000001",
  "context": { "surface": "home_feed", "device": "mobile", "locale": "en-US" },
  "k": 10,
  "exclude_items": ["i_000009"]
}
```

`k` must be between 1 and 50 and `exclude_items` may hold up to 200 ids.
Unknown fields are rejected with `422`. I chose strict validation so that a
client typo (`"surfce"`) fails loudly instead of silently ranking for the
default surface.

### Response

```json
{
  "request_id": "req_6f1c…",
  "model_version": "ranker-72ec1719-327e660f",
  "items": [
    { "item_id": "i_000008", "score": 0.36413, "rank": 1, "source": "ranker" }
  ],
  "fallback_used": false,
  "fallback_reason": null,
  "latency_ms": 6.151
}
```

Scores are always in [0, 1]. From the ranker they are calibrated
probabilities that the user acts on the item; for retrieval order they are
`(cosine + 1) / 2`; for popularity they are decayed counts normalised so the
top item in a bucket scores 1.0. Scores from different sources are not comparable, which is why
the pipeline orders by tier before score.

### Headers

| Header | Present | Meaning |
|---|---|---|
| `X-Request-ID` | always | The client's id if it is safe, otherwise a generated one |
| `X-Latency-Ms` | always | Server time from arrival to the start of the response |
| `X-Cache` | recommend | `hit` or `miss` |
| `X-Bucket` | recommend | Where the first item came from: `ranker`, `two_tower`, `surface_locale:…`, `surface:…`, `locale:…`, `global` |
| `X-Fallback` | when degraded | The fallback reason |
| `Retry-After` | on 429 | Seconds to wait (always 1) |

## The pipeline

`RankingPipeline` (`ranker/serving/pipeline.py`) has two sources, an optional
candidate retriever and a mandatory `PopularityStore`, and an optional ranker
that re-orders what the retriever returns. Popularity loads from a small
JSON artifact and cannot fail at request time, which is why it is always the
floor.

```
user has stored history?
  ├─ yes ─► candidates: 100 + |exclude| items from the configured source
  │           (two-tower: user tower + HNSW search; ALS: fold-in + exact scores)
  │           ├─ drop excluded items
  │           ├─ ranker loaded and ≥ 15 ms left? LambdaMART order, calibrated scores,
  │           │    then category diversity over the top k (if the decay is below 1);
  │           │    features and scores counted into the drift window
  │           │    ├─ not enough time ─► retrieval order        → ranker_skipped
  │           │    └─ ranker raised ──► retrieval order        → ranker_error
  │           ├─ fewer than k left? top up from popularity  → topped_up
  │           └─ rank by tier, then ranker position, then score
  ├─ no ──► popularity for the context                       → no_history
  └─ retriever raised ─► popularity for the context          → retrieval_error
```

The ranker, its features and its artifact are described in the
[ranking guide](ranking.md). The ranker is loaded only if its manifest names
the candidate source and version that are loaded, so it never re-orders
candidates from a model it was not trained on.

### Candidate sources

`RANKER_CANDIDATE_SOURCE` picks the model that supplies candidates: `two_tower`
(the default) or `als` ([ADR 0017](adr/0017-als-candidates-in-serving.md)).
Each source has its own artifact root and its own ranker root, because a
ranker learns the score scale and rank distribution of the candidates it was
trained on.

| | Two-tower | ALS |
|---|---|---|
| Artifact | `RANKER_RETRIEVAL_DIR` (`make retrieval`) | `RANKER_ALS_DIR` (`make als`) |
| Ranker | `RANKER_RANKER_DIR` (`make ranker`) | `RANKER_ALS_RANKER_DIR` (`make ranker-als`) |
| Per request | User tower over history and context, HNSW search | Fold-in of history (one f × f solve), score every item |
| Context used | Surface, locale, device | None |
| Response `source` and bucket without a ranker | `two_tower` | `als` |
| Response score without a ranker | (cosine + 1) / 2 | Predicted preference, clipped to [0, 1] |

I serve ALS without an index. At 4,174 items, scoring every item exactly
costs about 0.27 ms more than an HNSW search, and exact scores match the
evaluation bit for bit. The training code folds users in with the same
`fold_in` function, and `make als` refuses to publish an artifact unless its
candidates equal the fitted model's for 200 users.

If the configured source's artifact is missing or fails its checksums, the
service loads the other source and that source's ranker, and logs
`serving the fallback candidate source`. `/v1/model` shows both:

```json
"retrieval": {"source": "two_tower", "configured_source": "als", "version": "two_tower-…"},
"ranker": {"version": "ranker-…", "candidate_source": "two_tower"}
```

### Category diversity

With a category decay below 1.0, the ranker's top k is re-ordered so that
repeated categories are discounted ([ADR 0018](adr/0018-category-diversity.md);
the method is in the [ranking guide](ranking.md#category-diversity)). The decay
comes from the ranker's manifest, where `build_ranker` records the config's
`diversity.category_decay`; `RANKER_CATEGORY_DECAY` overrides it, and
`/v1/model` reports the one in use as `ranker.category_decay`. Items keep their
calibrated probability as the response score, so with diversity on a score is
not always lower than the one above it.

The pass is pure Python over the 100 candidates. Timed alone on one core over
2,000 RetailRocket-like inputs (100 catalog items with their real
categories), it takes 0.10 ms at p50 and 0.23 ms at p99 for a top 10, and
0.20 ms and 0.36 ms for a top 20. Another job was running on the machine at
the time, so the tail is if anything overstated. With the decay at 1.0 it
returns immediately.

### Drift monitoring

Each ranked request's feature rows and calibrated scores are counted into a
24-hour window against the reference stored in the ranker artifact. When a
window closes, the PSI of every feature and of the score is exported, and
`/v1/model` reports the window settings, the trending features and the last
window under `ranker.drift`. Counting takes 84 µs at p50 and 196 µs at p99 per
request; if it raises, the ranking is served unchanged. The method, the
thresholds and their measurement are in [Monitoring](monitoring.md).

Rankers trained on ALS candidates are versioned `ranker_als-…`. The result
cache is keyed by model version, so switching sources never serves results
cached under the other ranker.

### Online features

With `RANKER_FEATURES_REDIS_URL` set, the handler reads the user's current
history, positive count and last positive time from the online feature store
on every cache miss, before the pipeline runs. Retrieval embeds that history
instead of the artifact's, and the ranker uses it for its user features. Item
aggregates come from a copy of the store that a background task refreshes
every 30 seconds. A failed or slow read (5 ms timeout, own circuit breaker)
falls back to artifact features for that request, and the response is not
marked degraded: it is the same answer the service gave before the store
existed. `ranker_feature_source_total{source}` counts which source each
request used. [Online features](features.md) has the details.

A user unknown to the artifacts gets `no_history` until their first positive
event reaches the store. With the store enabled, those results are not cached,
so the next request can use the new history.

Exclusions are applied after retrieval rather than inside the index search.
Filtering inside HNSW would need per-request index state, and fetching
`100 + len(exclude)` candidates is enough to keep the list full.

### Popularity lookup

Popularity tables exist per surface and locale pair, per surface, per locale,
and globally. A lookup walks that ladder from most to least specific and fills
up to `k` items. Each item carries the index of the bucket it came from (its
tier), and ranking sorts by tier first. Without that rule a global item scored
0.9 would outrank a surface item scored 0.5, because each table is normalised
on its own.

### Fallback reasons

| Reason | Cached | When |
|---|---|---|
| `topped_up` | yes | The primary source was too short and broader buckets filled the rest |
| `surface_only` / `locale_only` / `global` | yes | Popularity had no table for the full context |
| `short_list` | yes | Fewer than `k` items exist after exclusions |
| `empty` | yes | Nothing could be returned |
| `no_history` | yes, unless the online store is enabled | Retrieval is loaded but the user has no stored or online history |
| `retrieval_error` | no | The retriever raised |
| `ranker_skipped` | no | Less than `RANKER_RANKER_BUDGET_MS` of the budget was left, so retrieval order was served |
| `ranker_error` | no | The ranker raised; retrieval order was served |
| `pipeline_error` | no | The pipeline raised; global popularity was served |
| `deadline_exceeded` | no | The budget was spent before ranking started |

Every reason increments `ranker_fallback_total{reason}`. The five
emergency reasons are never cached, so a transient failure costs one request
rather than five minutes of cached degradation.

## Result cache

The cache key is a SHA-1 of user, surface, locale, `k`, sorted exclusions and
the model version. Including the model version means a promotion invalidates
the cache without a flush.

Two backends share one async interface:

- **Memory**: an LRU with a TTL, per process. The default when Redis is not
  configured.
- **Redis**: `redis.asyncio` with a 10 ms timeout per call, behind a circuit
  breaker.

The breaker opens after 5 consecutive failures. While open, Redis is skipped
entirely, so a dead cache costs nothing. After 10 seconds it lets exactly one
probe through; success closes it and failure re-opens it. This also handles
reconnection: if Redis is down at startup, the service starts anyway and
begins using Redis once a probe succeeds.

I measured this with Redis pointed at an unroutable address: the breaker
opened after the first few requests, the service kept answering with 0 errors,
and p99 was 8.4 ms at 200 requests per second (logging at WARNING, processes
not pinned). The synchronous client the service used before had two 250 ms
timeouts per request and blocked the event loop while waiting, so the same
outage would have stalled every in-flight request.

## Deadline

`RANKER_REQUEST_TIMEOUT_MS` (default 50) is measured from the moment the
middleware sees the request, so time spent queued counts against it. If the
budget is gone after the cache lookup, the handler serves global popularity
with `deadline_exceeded` and skips both ranking and the cache write.

There is a second, softer threshold. If some budget is left but less than
`RANKER_RANKER_BUDGET_MS` (default 15), retrieval still runs but the ranker
does not, and the response says `ranker_skipped`. Retrieval order is a much
better answer than global popularity, and it costs well under a millisecond.

Neither check can interrupt a ranking call that has already started; Python
offers no safe way to cancel synchronous CPU work. In practice retrieval and
the ranker together take one to two milliseconds, so the deadline matters when the process is saturated and
requests queue, which is exactly when skipping ranking helps.

## Load shedding

`ObserveMiddleware` counts in-flight recommend requests. Above
`RANKER_MAX_INFLIGHT` (default 256) it answers `429` with `Retry-After: 1`
before the request reaches FastAPI, and increments `ranker_shed_total`.
Health, readiness and metrics are never shed, so an overloaded pod still looks
alive to Kubernetes and still reports why it is struggling.

The middleware is written as plain ASGI rather than with FastAPI's
`@app.middleware("http")`, which wraps every request in extra tasks and
streams. Together with queued logging (below), this change took median
latency from about 3.8 ms to 3.0 ms in the setup described under latency
measurements.

## Request log

Each recommend call writes one JSON line:

| Field | Purpose |
|---|---|
| `request_id` | Joins the response to impressions and outcomes |
| `user_hash` | Salted SHA-256 of the user id, first 16 hex characters |
| `surface`, `device`, `locale` | Context |
| `model_version`, `bucket` | Attribution |
| `candidate_count`, `fallback_used`, `fallback_reason` | Pipeline behaviour |
| `cache` | `hit` or `miss` |
| `features` | `online` or `artifact` on a miss with the online store enabled; otherwise null |
| `items` | `[item_id, score]` pairs in rank order |
| `cache_ms`, `features_ms`, `rank_ms`, `latency_ms` | Stage timings |

Logging goes through a `QueueHandler`: the request thread copies the record
onto an in-memory queue and a background thread formats and writes it.
Writing JSON to stdout synchronously put the latency of the log pipe or file on
every request.
`flush_logging()` drains the queue, and the listener stops cleanly at exit.

## Latency measurements

`scripts/loadtest.py` sends requests open-loop: request *n* is scheduled at
`n / rps` seconds, regardless of how earlier requests went. Latency is
measured from the scheduled time, not from when the client got around to
sending, so time spent queued behind the client's own concurrency limit
counts. Without that, a slow server makes the client send less, and the
measurement improves exactly when the service gets worse.

For the numbers in the README I pinned one uvicorn worker to CPU 0 and the
load generator to CPU 1 with `taskset`, ran 200 requests per second for 20
seconds, and kept request logging at INFO. Running both on the same cores
produced p99 anywhere from 25 to 137 ms, which said more about CPU contention
than about the service.

| Configuration | p50 | p99 |
|---|---:|---:|
| Popularity only, cache on (3 runs) | 3.0–3.1 ms | 8.1–10.6 ms |
| Two-tower retrieval, cache off (2 runs) | 4.6 ms | 9.1–11.3 ms |
| Retrieval plus LambdaMART ranker, cache off (3 runs) | 5.2–5.4 ms | 11.0–13.6 ms |
| Ranking step only, retrieval order | 0.65 ms | 1.3 ms |
| Ranking step only, with the ranker | 1.6 ms | 3.1 ms |

The ranker rows were measured after the ranker was added, in the same session
as the retrieval-only row above them, so the two are directly comparable.

**Candidate sources on RetailRocket.** I measured both sources on the
RetailRocket artifacts built from `configs/retailrocket/` (4,174 items,
two-tower with 64 dimensions, ALS with 128 factors), with their rankers, using
the same pinning and rate as above. The cache was off (`RANKER_CACHE_TTL_S=0`),
and requests came from 2,000 users with a stored history in both artifacts
(`--users-file`). I alternated the two sources over three runs each, with a
fresh process and a 5-second warm-up before each run.

| Configuration | p50 | p99 |
|---|---:|---:|
| Two-tower candidates and ranker (3 runs) | 4.21–4.36 ms | 10.2–17.4 ms |
| ALS candidates and ranker (3 runs) | 4.56–4.74 ms | 13.6–15.5 ms |
| Two-tower retrieval call only (2 passes, 2,000 users) | 0.12 ms | 0.20 ms |
| ALS retrieval call only (2 passes, 2,000 users) | 0.38–0.40 ms | 0.48–0.70 ms |

`ranker_fallback_total` recorded nothing in any run, so every request was
ranked. ALS costs about 0.3 ms at the median, which matches the retrieval
call alone; at the tail the run-to-run spread is larger than the difference.

One worker on one core saturates at about 330 requests per second. Beyond that
latency climbs into seconds, because the queue grows faster than it drains.
The fix is more workers or replicas; the HPA in `deploy/k8s` scales on CPU.

## Configuration

| Variable | Default | Effect |
|---|---|---|
| `RANKER_POPULARITY_PATH` | `artifacts/popularity.json` | Popularity artifact |
| `RANKER_ALLOW_MISSING_ARTIFACT` | `true` | If false, refuse to start without it |
| `RANKER_CANDIDATE_SOURCE` | `two_tower` | Candidate model, `two_tower` or `als`; the other is the load-time fallback |
| `RANKER_RETRIEVAL_DIR` | `artifacts/retrieval` | Two-tower artifact root with a `LATEST` pointer |
| `RANKER_ALS_DIR` | `artifacts/als` | ALS artifact root with a `LATEST` pointer |
| `RANKER_RETRIEVAL_CANDIDATES` | `100` | Candidates fetched from the index |
| `RANKER_RETRIEVAL_EF_SEARCH` | `128` | HNSW search breadth |
| `RANKER_RETRIEVAL_HISTORY_LEN` | `20` | History items fed to the user tower or folded into ALS |
| `RANKER_RANKER_DIR` | `artifacts/ranker` | Root of rankers trained on two-tower candidates |
| `RANKER_ALS_RANKER_DIR` | `artifacts/ranker_als` | Root of rankers trained on ALS candidates |
| `RANKER_CATEGORY_DECAY` | empty | Category diversity of the ranker's top k, in (0, 1]; 1.0 is off; empty uses the ranker artifact's |
| `RANKER_RANKER_BUDGET_MS` | `15` | Minimum budget left for the ranker to run; below it, retrieval order is served |
| `RANKER_DRIFT_WINDOW_S` | `86400` | Length of a drift window in seconds; 0 turns drift monitoring off |
| `RANKER_DRIFT_MIN_REQUESTS` | `100` | A window with fewer sampled requests is dropped |
| `RANKER_DRIFT_SAMPLE_EVERY` | `1` | Count one ranked request in this many |
| `RANKER_FEATURES_REDIS_URL` | empty | Online feature store; empty means artifact features only |
| `RANKER_FEATURES_PREFIX` | `feat` | Key prefix in the feature store |
| `RANKER_FEATURES_TIMEOUT_MS` | `5` | Timeout for the per-request user read |
| `RANKER_FEATURES_REFRESH_S` | `30` | Seconds between reads of all item aggregates |
| `RANKER_REDIS_URL` | empty | Empty means in-memory cache |
| `RANKER_CACHE_TTL_S` | `300` | Cache entry lifetime |
| `RANKER_REDIS_TIMEOUT_MS` | `10` | Per-call Redis timeout |
| `RANKER_BREAKER_FAILURE_THRESHOLD` | `5` | Failures before the breaker opens |
| `RANKER_BREAKER_RESET_S` | `10` | Seconds before a probe |
| `RANKER_REQUEST_TIMEOUT_MS` | `50` | Request budget |
| `RANKER_MAX_INFLIGHT` | `256` | Concurrent recommend requests before 429 |
| `RANKER_LOG_USER_SALT` | `ranker` | Salt for `user_hash`; set from a secret in production |
| `RANKER_MODEL_VERSION` | `popularity-0.1.0` | Version reported when neither a candidate nor a ranker artifact is loaded |
