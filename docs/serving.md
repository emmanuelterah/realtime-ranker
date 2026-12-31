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
| `X-Arm` | recommend, while experiments run | The user's arm in each experiment it is in, as `name=arm` pairs ([Canaries](experiments.md)) |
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
decay for the ranker's candidate source (`diversity.by_source`, else
`diversity.category_decay`); `RANKER_CATEGORY_DECAY` overrides it, and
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
cache key includes the source-family artifact identities and versions, so
switching sources or promoting a new model never serves results cached under
the other model.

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

The cache key is a SHA-1 of user, surface, locale, device, `k`, sorted
exclusions, the model version, the loaded artifact identities and versions
(popularity, retriever source/version, ranker version), category decay,
candidate count and canary variant identity. Including all of these means a
promotion, source switch, parameter experiment or cache-visible context change
never serves results computed under another configuration, without a flush.

Two backends share one async interface:

- **Memory**: an LRU with a TTL, per process. The default when Redis is not
  configured.
- **Redis**: `redis.asyncio` with a 10 ms timeout per call, behind a circuit
  breaker.

The breaker opens after 5 consecutive failures. While open, Redis is skipped
entirely, so a dead cache costs nothing. After 10 seconds it lets exactly one
probe through; success closes it and failure re-opens it. A cancelled probe
releases its slot without counting as a success or failure, so the next
request can probe. This also handles reconnection: if Redis is down at startup,
the service starts anyway and begins using Redis once a probe succeeds.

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

## Hot reload

A model is retrained and published far more often than the service code
changes. Before hot reload, a new artifact took effect only when the process
restarted, which in Kubernetes means a rolling deploy, and the restart also
emptied the result cache and the drift windows. Now the service picks up newly
published artifacts by itself, every `RANKER_RELOAD_INTERVAL_S` (30 s by
default; 0 turns it off).

**Detecting a publish.** Each check reads the popularity file's size and
modification time and the four `LATEST` pointers (two-tower, ALS and the two
ranker roots). That costs a few `stat` calls. When this signature changes, the
next check must see the same signature before anything is loaded. Publishing a
retrieval artifact and the ranker trained on it is two writes; without this
settle period, a check between them would load the new retriever with the old
ranker, which refuses it as built for another retrieval version. Waiting one
interval also means a popularity file still being written is not read.

**Building and checking a candidate.** The new pipeline is built in a worker
thread by the same `build_pipeline` start-up uses, so it gets the same
checksums, feature-list check and ranker-to-retriever matching. Then:

1. **Nothing may be lost.** If the serving pipeline has a component (popularity,
   retrieval or ranker) that the candidate lacks, it is rejected. At start-up
   it is right to serve whatever loads; at reload, something better is already
   serving. Removing a component on purpose takes a restart.
2. **It must answer.** A smoke test ranks the first 20 users the retriever
   knows (or makes one popularity request without retrieval) and rejects the
   candidate on any `ranker_error`, `retrieval_error`, `pipeline_error` or empty
   list.
3. **It must be new.** If every component has the version already serving,
   nothing is swapped.

**Swapping.** The candidate gets its own drift monitor, the online features
handler starts refreshing it and hands it the current item aggregates, its
data times go to the gauges, and then `app.state.pipeline` is replaced with one
assignment on the event loop. A request reads the pipeline once at its start,
so requests already running finish on the version they started with, and
every later request uses the new one. The result cache is keyed by model
version, so nothing cached under the old version is served afterwards.

**Refusals.** A rejected or failed candidate is logged (`model reload refused;
keeping the serving models`), counted in
`ranker_model_reloads_total{result="rejected"|"failed"}`, shown in `/v1/model`
under `reload.last_error`, and raises the `ModelReloadRefused` warning. A
permanent rejection is remembered for that signature; a transient failure
(for example a load error that may clear) is retried on the next check. The
reload loop records an unexpected check exception and keeps polling. Rolling
back is publishing again: pointing `LATEST` at the previous version is just
another change.

### Measurements

I measured reloads under load with the method of the
[latency measurements](#latency-measurements): one uvicorn worker on CPU 0,
the client on CPU 1, 200 requests per second open-loop for 40 seconds, the
result cache off, INFO logging, and `RANKER_RELOAD_INTERVAL_S=1`. Twenty
seconds in, the client published either a new ranker version, or a new
retrieval version and a ranker built on it (copies of the artifacts under new
version names). The "reload window" runs from the publish until one second
after the first response from the new version, about 520 requests.

| Artifacts | Publish | Reload (load and check) | First new response after the publish | Reload window p99 | Errors |
|---|---|---:|---:|---:|---:|
| Synthetic (400 items) | ranker | 0.09 s | 1.5 s | 8.9 ms | 0 |
| Synthetic | retrieval and ranker | 0.06 s | 1.6 s | 7.8 ms | 0 |
| RetailRocket (4,174 items, 17,370 users), 3 runs | ranker | 0.15–0.29 s | 1.57–1.75 s | 20.8–157.8 ms | 0 |
| RetailRocket, 3 runs | retrieval and ranker | 0.15–0.25 s | 1.59–1.64 s | 20.3–82.7 ms | 0 |

No run had a `ranker_error`, `retrieval_error`, `pipeline_error` or
`deadline_exceeded` response, and after the swap every response came from the
new version, apart from up to 16 per run that were in flight at that moment
(the client keeps 50 connections, so sending order is not arrival order). The
median inside the reload windows (4.3–5.2 ms) is about the same as before them
(4.6–5.6 ms).

The tail does rise. To see by how much, I cut a 40-second RetailRocket run
without any reload into windows of the same length: their p99 ranged from
8.2 to 145.8 ms, with a median of 10.7 ms. The six reload windows have a
median p99 of 34.5 ms. Building and checking a RetailRocket candidate takes
about 75 ms of CPU on its own (36 ms to build, 38 ms for the smoke test), and on
a worker with one core that time is taken from requests. Reloads happen when a
model is published, not every interval, so this is a cost of a few hundred
milliseconds per publish.

Memory is released. On the RetailRocket artifacts the worker grew from 195 MB
to 226 MB at the first reload, while two pipelines briefly coexisted, and then
stayed at 235 MB through 20 reloads that alternated between two
retrieval-and-ranker pairs. A test checks that a replaced pipeline is garbage
collected.

### Shadow trials

The checks above catch a candidate that cannot load or cannot answer. They do
not catch one that answers differently: a training run that lost an input,
a calibration that moved, a model that ranks the same candidates in another
order. With `RANKER_SHADOW_REQUESTS` above 0, a candidate that passes the
checks does not serve yet. It ranks live requests in the shadow first, and
only a passing trial swaps it in.

- **What it ranks.** After a freshly ranked, undegraded response is sent, one
  such request in `RANKER_SHADOW_SAMPLE_EVERY` is ranked again by the candidate,
  with the same context, exclusions, user and online user features. Cached
  and degraded responses are skipped, since there is nothing comparable to
  compare. The served response is never touched: the candidate runs as a
  background task after the response has gone.
- **What it measures.** For each request, the share of the served top k that
  the candidate also put in its top k; all served and candidate scores; whether
  the candidate hit an error; and its time to rank.
- **The verdict**, after `RANKER_SHADOW_REQUESTS` requests: the candidate fails
  if its error rate is above `RANKER_SHADOW_MAX_ERROR_RATE` (0), its mean
  overlap is below `RANKER_SHADOW_MIN_OVERLAP` (0.5), the PSI of its scores in
  deciles of the served scores is above `RANKER_SHADOW_MAX_SCORE_PSI` (0.25), or
  its p99 is above `RANKER_SHADOW_MAX_P99_MS` (50). A trial still short of
  requests after `RANKER_SHADOW_TIMEOUT_S` (1 h) fails.
- **Afterwards.** A pass swaps the candidate in as any reload does. A fail is a
  refusal like any other: logged, shown in `/v1/model`, counted as `rejected`,
  and raising `ModelReloadRefused`. A newer publish during a trial replaces
  the trial. `/v1/model` shows the running trial under `reload.shadow`.

The trial judges whether a candidate behaves like the model serving now, not
whether it is better. A deliberate change of model can fail it; the operator
then loosens the bound for that rollout. Whether a model is better is a
question for offline gates and, eventually, an A/B test.

Shadow trials are off by default, because how long one takes depends on
traffic: at 200 requests per second and 1 in 4 sampled, 2,000 requests take
40 seconds; at 1 request per second they take over two hours and the trial
times out.

**What the trial sees.** I served the RetailRocket two-tower ranker as in the
measurements above, published one candidate 10 seconds into the run, and let a
trial of 2,000 requests run with the bounds opened wide, so that every trial
reported its measures. The candidates were the same model under another
version name, and three rankers built with `build_ranker` on the same snapshot
and retrieval artifact: one with another LightGBM seed (a retrain that
differs only by chance), one with 5 trees instead of 150 (an underfit run),
and one built without the catalog file (a training run that silently lost
an input). Validation NDCG@10 is from each build's own calibration window.

| Candidate | Validation NDCG@10 | Overlap of the top 10 | Score PSI | Errors | Verdict at the defaults |
|---|---:|---:|---:|---:|---|
| Same model (1 run) | 0.669 | 1.000 | 0.000 | 0 | pass |
| Another seed (4 runs) | 0.670 | 0.952–0.953 | 0.148–0.185 | 0 | pass |
| 5 trees (2 runs) | 0.661 | 0.847–0.850 | 0.111–0.179 | 0 | pass |
| No catalog (2 runs) | 0.669 | 0.836–0.838 | 0.921–0.929 | 0 | **fail**: score PSI |

The measures repeat closely between runs. The catalog-less ranker is the case
the trial is for: its validation NDCG matches the serving model's, so an
offline gate would let it through, but without categories its calibrated
scores sit elsewhere (PSI 0.92), and category diversity has nothing to work
with. The score bound of 0.25 sits above every healthy retrain I measured
(at most 0.185) and far below this one. The 5-tree ranker passes: it is only
slightly worse, and the trial cannot tell slightly worse from different. The
overlap bound of 0.5 is for gross failures; no candidate here came near it.

**What it costs.** Ranking a sampled request again doubles the work for that
request, on the same core. Sampling every request at 200 requests per second
saturated the worker: in six runs the served p99 during the trial was between
72 ms and 1.04 s (16–112 ms before it), the p50 reached 76 ms in one run, and
one run had 4 client timeouts. Sampling 1 in 4 (the default) left serving where it was, a p50 of
4.6–4.8 ms and a p99 of 8.7–14.2 ms during five trials, against 4.5–5.1 ms
and 8.0–98 ms before them.

### Probation and rollback

Some problems only show once a model serves all the traffic: a ranker that is
fine on twenty smoke requests and on a sample in the shadow, but too slow for
the worker at full load, or one that raises for users the sample missed. So
after every swap the new models are on probation for `RANKER_ROLLBACK_PROBATION_S`
(300 s by default; 0 turns it off), and the replaced pipeline stays in memory
until it ends.

- **The baseline.** Every freshly ranked request (cache hits are left out, since
  every key misses right after a swap) is recorded with its model version,
  fallback reason and handler latency. At a swap, the last 2,000 requests of
  the serving version are the baseline.
- **Loop lag.** Handler latency starts when the request reaches the
  application, so it cannot see requests waiting for an overloaded event loop.
  A background task sleeps 50 ms and records how late it wakes; that lag is the
  wait a new request would have. Samples from before the swap are its
  baseline, and it is exported as `ranker_event_loop_lag_seconds`.
- **The guardrails.** The new models fail probation if their error rate
  (`ranker_error`, `retrieval_error`, `pipeline_error`) exceeds 1%; their
  degraded rate (`deadline_exceeded`, `ranker_skipped`) exceeds the baseline's
  by more than 5 points; their handler p99 exceeds both twice the baseline's and
  50 ms; or the loop-lag p99 exceeds both twice the baseline's and 100 ms. The
  request guardrails wait for 500 requests. Loop lag is judged from 5 seconds
  after the swap without waiting, because an overloaded worker completes few
  requests, and waiting for them would delay the rollback that relieves it.
- **Rolling back.** On a breach the replaced pipeline is swapped straight back,
  the publish is refused as if it had failed its checks (so it is not retried),
  `ranker_model_reloads_total{result="rolled_back"}` counts it, and the
  `ModelRolledBack` alert fires. `/v1/model` shows a running probation under
  `reload.probation`, with both sides' measures.
- **Passing.** Once the probation time is up, the new models are kept and the
  old ones released. With fewer than 500 requests by then there is too little to
  judge, and the models are kept with a note in the log.

While a probation runs, the reloader checks every second, whatever
`RANKER_RELOAD_INTERVAL_S` is, and newer publishes wait until it ends.

**What it catches.** As in the measurements above, one worker on one core
served the RetailRocket models with the result cache off, with the probation
shortened to 60 seconds. At 200 requests per second this worker now ran close
to saturation even before any swap (loop-lag p99 between 87 and 556 ms across
three runs), which made before-and-after comparisons meaningless, so I loaded
it at 100. Twenty seconds in, I published one of three candidates: the
other-seed ranker from the shadow measurements, and two rankers whose scores
are identical to the serving one's but which cost more, made by repeating its
150 trees 4 or 20 times with every leaf value divided by 4 or 20. On 100 rows of
random inputs they take 3.2 and 58 ms to predict, against 0.75 ms.

| Candidate | Runs | Outcome | Handler p99, baseline → probation | Loop-lag p99, baseline → probation |
|---|---:|---|---:|---:|
| Another seed | 2 | kept after 60 s | 5.1–6.5 → 5.1–5.3 ms | 4.9–8.4 → 4.4–5.8 ms |
| 4× the trees | 1 | kept after 60 s | 5.2 → 7.2 ms | 12.4 → 7.1 ms |
| 20× the trees | 2 | rolled back after 7 s and 5 s | 6.7–8.2 → 59–66 ms | 7.4–25.7 → 1,011–1,574 ms |

The 20× ranker saturates the worker: requests queue, and clients wait seconds.
It was rolled back on loop lag alone, after 196 and 158 requests. From the
publish until clients were back under 50 ms took 9 to 10 seconds, with 148 and
111 requests timing out at the client's 2 s limit. A first version that waited
for 500 requests before judging anything rolled the same ranker back only
after 18 seconds; clients were over 50 ms for 33 seconds, with 333 timeouts.
The 4× ranker made ranking slower but stayed well inside the guardrails at
this load, and was kept: probation guards against harm to serving, not against
a model that costs more but still fits.

### Where artifacts come from

Hot reload only needs the artifact directories to change. By default, Docker
Compose mounts `./artifacts` into the API, so a build on the host reaches a
running service, and the Kubernetes image has the artifacts baked in, so there
a new model means a new image. For both, there is a second way: publish
artifacts to an S3-compatible bucket and let a puller next to the API bring
them in.

**The bucket.** Files are stored once, by content:

```
ranker/blobs/<sha256>                    file contents
ranker/<kind>/<version>/manifest.json    the artifact's manifest: file name -> sha256
ranker/<kind>/LATEST                     the published version
```

The kinds are `popularity`, `retrieval`, `als`, `ranker` and `ranker_als`.
The manifest is the one the artifact was built with, the same file the server
checks checksums against, so nothing new has to be trusted. The popularity
file, which has no manifest, gets one versioned by its own hash.

**Publishing** (`python -m ranker.sync.publish <kind> <path>`, or
`make publish-artifacts` for everything under `artifacts/`) checks every file
against its manifest, uploads the blobs the bucket does not have, writes the
manifest, and moves `LATEST` last. A reader that sees a pointer therefore finds
everything it names; a publish that fails halfway leaves the old pointer.

**Pulling** (`python -m ranker.sync.pull`) checks each kind every 30 s
(`RANKER_SYNC_INTERVAL_S`), popularity and retrievers before rankers. For a new
version it builds a hidden `.partial-<version>` directory next to the
existing ones. Files whose hash a local version already holds are copied from
it only after the local copy verifies; a corrupt local copy falls back to the
bucket, the rest are downloaded, and every file is hashed against the
manifest. Only then is the directory renamed into place and `LATEST` replaced,
each in one rename, so hot reload never sees half a version. An existing
version directory is reused only after its manifest and every file hash are
verified; otherwise it is rebuilt, including a corrupt pinned version before a
canary spec is kept. A failed check deletes the partial directory and leaves
the server as it was; the next interval tries again. The popularity file is
replaced the same way. The three newest versions of each kind are kept
(`RANKER_SYNC_KEEP_VERSIONS`), the serving one always among them. Shipping
refreshes the bucket listing on every pass before deleting a local file, and
pulling request logs skips keys that would escape the destination directory.

**Where it runs.** In Kubernetes, the overlay in `deploy/k8s/object-storage/`
adds two containers from the `sync` image to each pod, sharing an `emptyDir`
with the API: an init container that pulls once before the API starts, and a
sidecar that keeps pulling. In Docker Compose, `docker-compose.objectstore.yml`
does the same with the MinIO already in the stack. The serving image is
unchanged; boto3 lives only in the sync image. Credentials come from boto3's
usual sources: `AWS_*` environment variables, a profile, or the pod's IAM role.

**Measured.** I ran a local S3 (moto's server) with the RetailRocket
artifacts, an API on one core at 100 requests per second with hot reload
checking every second, and the puller checking every second.

| Step | Result |
|---|---|
| First publish: popularity, retrieval, ranker | 144 KB, 5.9 MB and 2.0 MB uploaded, about 0.5 s each |
| First pull into empty directories (`--once`) | 0.6–0.7 s |
| Publishing the other-seed ranker | 3 of 5 files uploaded (682 KB); `state.npz` and `vocab.json` were already stored (1.36 MB, 67%) |
| Its pull | 682 KB downloaded, 1.36 MB copied from the serving version |
| Publish finished → pulled | 0.69–0.77 s (3 runs) |
| Publish finished → new version serving | 1.96–2.80 s (3 runs) |
| Client errors over the three runs | 0 |

The time to serve is two intervals and a load: the puller's next check, then
hot reload's settle period. With the defaults (30 s each), a publish serves
within about 1.5 minutes. The bucket was local, so transfer times here say
nothing about a real network; the byte counts and the ordering hold anywhere.

### Canaries

Besides replacing the serving models, a publish can serve pinned candidate
versions to a hashed share of users while everyone else keeps the current
ones. A spec file next to the artifacts (`RANKER_CANARY_PATH`) starts, updates
and stops the canary on the hot-reload interval, the sidecar syncs it from the
bucket, and `python -m ranker.sync.canary` edits it. Shadow trials and
probation see only control requests. [Canaries and A/B tests](experiments.md)
covers the design, the analysis and the measurements.

## Request log

Each recommend call writes one JSON line:

| Field | Purpose |
|---|---|
| `request_id` | Joins the response to impressions and outcomes |
| `user_hash` | Salted SHA-256 of the user id, first 16 hex characters |
| `surface`, `device`, `locale` | Context |
| `model_version`, `bucket` | Attribution |
| `arms` | The user's arm in each running experiment it is in, as a map; null without experiments |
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
| `RANKER_RELOAD_INTERVAL_S` | `30` | Seconds between checks for newly published artifacts; 0 turns hot reload off |
| `RANKER_SHADOW_REQUESTS` | `0` | Requests a reloaded candidate must rank in a shadow trial before it serves; 0 swaps without a trial |
| `RANKER_SHADOW_SAMPLE_EVERY` | `4` | Shadow-rank one eligible request in this many |
| `RANKER_SHADOW_MIN_OVERLAP` | `0.5` | Minimum mean share of the served top k that the candidate also ranks in its top k |
| `RANKER_SHADOW_MAX_SCORE_PSI` | `0.25` | Maximum PSI of the candidate's scores against the served scores |
| `RANKER_SHADOW_MAX_ERROR_RATE` | `0` | Maximum share of shadow requests on which the candidate hits an error |
| `RANKER_SHADOW_MAX_P99_MS` | `50` | Maximum p99 of the candidate's ranking time |
| `RANKER_SHADOW_TIMEOUT_S` | `3600` | A trial short of requests after this long fails |
| `RANKER_ROLLBACK_PROBATION_S` | `300` | Seconds swapped-in models are on probation, with the replaced ones kept to roll back to; 0 turns it off |
| `RANKER_ROLLBACK_MIN_REQUESTS` | `500` | Requests before the request guardrails judge anything |
| `RANKER_ROLLBACK_MAX_ERROR_RATE` | `0.01` | Maximum share of requests hitting an error |
| `RANKER_ROLLBACK_MAX_DEGRADED_INCREASE` | `0.05` | Maximum rise in the share of degraded responses over the baseline |
| `RANKER_ROLLBACK_MAX_P99_RATIO` | `2.0` | Handler and loop-lag p99 breach above this multiple of their baselines, if also above their floors |
| `RANKER_ROLLBACK_MIN_P99_MS` | `50` | Floor for the handler p99 guardrail |
| `RANKER_ROLLBACK_MIN_LAG_MS` | `100` | Floor for the loop-lag guardrail |
| `RANKER_ROLLBACK_LAG_AFTER_S` | `5` | Loop lag is judged from this long after the swap, without waiting for requests |
| `RANKER_ROLLBACK_BASELINE_REQUESTS` | `2000` | Requests of the replaced models kept as the baseline |
| `RANKER_SYNC_BUCKET` | `ranker-artifacts` | Bucket artifacts are published to and pulled from |
| `RANKER_SYNC_PREFIX` | `ranker/` | Key prefix inside the bucket |
| `RANKER_SYNC_ENDPOINT_URL` | (empty: AWS) | S3-compatible endpoint, such as MinIO |
| `RANKER_SYNC_REGION` | `us-east-1` | Bucket region |
| `RANKER_SYNC_INTERVAL_S` | `30` | Seconds between pulls |
| `RANKER_SYNC_KEEP_VERSIONS` | `3` | Versions of each kind kept on local disk |
| `RANKER_SYNC_METRICS_PORT` | `9100` | Port of the puller's Prometheus metrics; 0 serves none |
| `RANKER_CANARY_PATH` | `artifacts/canary.json` | Experiment spec; while it exists, each experiment's share of users is served by its pinned versions and parameters. The puller writes it from the bucket |
| `RANKER_DRIFT_WINDOW_S` | `86400` | Length of a drift window in seconds; 0 turns drift monitoring off |
| `RANKER_DRIFT_MIN_REQUESTS` | `100` | A window with fewer sampled requests is dropped |
| `RANKER_DRIFT_SAMPLE_EVERY` | `1` | Count one ranked request in this many |
| `RANKER_SERVE_LOG_DIR` | empty | Directory for request-log segments, `recommend` records only, for shipping to the promotion job ([scheduled promotion](experiments.md#running-it-on-a-schedule-in-kubernetes)); empty writes none |
| `RANKER_SERVE_LOG_SEGMENT_S` | `300` | A segment is finished after this many seconds |
| `RANKER_SERVE_LOG_SEGMENT_BYTES` | `67108864` | A segment is finished after this many bytes |
| `RANKER_FEATURES_REDIS_URL` | empty | Online feature store; empty means artifact features only |
| `RANKER_FEATURES_REDIS_CLUSTER` | `false` | The feature store URL names a node of a Redis Cluster |
| `RANKER_FEATURES_ITEM_SHARDS` | `256` | Feature writer: item shards of a new store, the unit spread over cluster nodes ([Redis Cluster](features.md#redis-cluster)) |
| `RANKER_FEATURES_PREFIX` | `feat` | Key prefix in the feature store |
| `RANKER_FEATURES_TIMEOUT_MS` | `5` | Timeout for the per-request user read |
| `RANKER_FEATURES_REFRESH_S` | `30` | Seconds between reads of all item aggregates |
| `RANKER_FEATURES_METRICS_PORT` | `0` | Feature writer: port of its Prometheus metrics; 0 serves none |
| `RANKER_FEATURES_DEDUPE_TTL_S` | `604800` | Feature writer: seconds an event id is remembered to drop redeliveries; sets most of the store's memory ([sizing](features.md#running-it-in-kubernetes)) |
| `RANKER_FEATURES_WRITE_TIMEOUT_S` | `5` | Feature writer: socket timeout of its Redis calls |
| `RANKER_FEATURES_RETRY_S` | `120` | Feature writer: how long it retries a call that fails on a connection or cluster error before exiting ([failover](features.md#failover-and-moving-slots)) |
| `RANKER_FEATURES_REWIND_S` | `900` | Feature writer: how far back it replays the stream when a store primary is replaced ([failover](features.md#failover-and-moving-slots)) |
| `RANKER_INGEST_METRICS_PORT` | `0` | Ingestion: port of its Prometheus metrics; 0 serves none |
| `RANKER_OUTCOME_CLICK_WINDOW_S` | `1800` | Feature writer and outcome report: an interaction this soon after an impression is a click |
| `RANKER_OUTCOME_CONVERSION_WINDOW_S` | `86400` | Feature writer and outcome report: a purchase this soon after an impression is a conversion |
| `RANKER_OUTCOME_MAX_TRACKED` | `1000000` | Feature writer: impressions (and lists) tracked at most, about 440 bytes each |
| `RANKER_REDIS_URL` | empty | Empty means in-memory cache |
| `RANKER_CACHE_TTL_S` | `300` | Cache entry lifetime |
| `RANKER_REDIS_TIMEOUT_MS` | `10` | Per-call Redis timeout |
| `RANKER_BREAKER_FAILURE_THRESHOLD` | `5` | Failures before the breaker opens |
| `RANKER_BREAKER_RESET_S` | `10` | Seconds before a probe |
| `RANKER_REQUEST_TIMEOUT_MS` | `50` | Request budget |
| `RANKER_MAX_INFLIGHT` | `256` | Concurrent recommend requests before 429 |
| `RANKER_LOG_USER_SALT` | `ranker` | Salt for `user_hash`; set from a secret in production |
| `RANKER_MODEL_VERSION` | `popularity-0.1.0` | Version reported when neither a candidate nor a ranker artifact is loaded |
