# realtime-ranker

A real-time recommendation service: given a user and the context of a request,
it returns a ranked list of items in a few milliseconds, and it learns from the
impressions and interactions it logs.

I built it end to end: event ingestion, an offline store, leakage-safe
evaluation, two-tower retrieval with an HNSW index, a calibrated LambdaMART
ranker over the retrieved candidates, an online feature store that keeps
user history and item popularity current from the event stream, and a serving
layer that degrades gracefully when any dependency fails. The model is a small part of
the work. Most of the effort went into the parts that decide whether a
recommender can be trusted in production: correct labels, reproducible
metrics, explicit fallbacks, and a latency budget that holds under load.

## The problem

Ranking systems fail quietly. A feature computed with tomorrow's data makes
offline metrics look excellent and online metrics collapse. A cache outage
turns a 5 ms service into a 500 ms one. A model file corrupted in transit
serves garbage with a 200 status. None of these show up as exceptions.

I designed this project around those failure modes. Every request says whether
it was degraded and why. Training reads only content-addressed snapshots, so a
metric can always be traced to the exact bytes it came from. Point-in-time
rules are enforced in one place and tested directly. A new model has to clear
explicit promotion gates before it ships, and the serving process refuses an
artifact whose checksums do not match.

## What it does today

| Area | What exists |
|---|---|
| Serving | FastAPI service with a retrieve-then-rank pipeline, a per-request deadline, load shedding (429), a Redis result cache behind a circuit breaker, structured request logs and Prometheus metrics |
| Retrieval | Two-tower model trained in PyTorch, served from NumPy and a faiss HNSW index; implicit ALS as a collaborative baseline; popularity as the fallback for users without history |
| Ranking | LightGBM LambdaMART over the 100 retrieved candidates with 24 point-in-time features and isotonic calibration; retrieval order as the fallback |
| Online features | A Redis feature store, on one instance or a Redis Cluster, written from the event stream by a deduplicating writer that retries through a failover and replays what it lost; serving reads the user per request and item aggregates every 30 s, and falls back to artifact features |
| Monitoring | Freshness and PSI drift with alert rules, click-through and conversion per model version online and in an offline report, and Grafana dashboards generated from code |
| Releases | Hot reload with shadow trials and probation, artifacts from object storage, and concurrent experiments in layers, each judged by a planned A/B analysis |
| Data | Ingestion from JSONL files or Kafka (at-least-once), validation with stable rejection codes and dead letters, a date-partitioned Parquet store, content-addressed snapshots and data contracts; ingestion serves metrics with alerts on a stop, rejections and lag |
| Evaluation | Labels from outcomes credited to the list they name, or by an ASOF join to the latest impression, time-based splits with a cold-start holdout, retrieval and ranking metrics with bootstrap intervals, calibration error, promotion gates with paired lift intervals, and a reproducibility check; run on synthetic data and on the public RetailRocket log |

## Results

### Real data: RetailRocket

I ran the same pipeline on a subset of RetailRocket, a public 4.5-month log
from a real shop: 17,370 visitors with at least 5 events, 4,174 items with at
least 20, and 185,455 events. Model settings were tuned on its validation
split only. The log
has no impressions, so the converter builds a 9-item slate around each view,
with distractors drawn from popularity before that view. The
[real-data evaluation](docs/retailrocket.md) explains every filtering choice
and what it costs. Test split, 16,564 requests (27 August to 17 September
2015). Full reports: [`reports/retailrocket/`](reports/retailrocket/).

| Model | Recall@100 | Recall@10 | NDCG@10 (95% CI) |
|---|---:|---:|---|
| Popularity | 0.149 | 0.038 | 0.020 [0.018, 0.022] |
| ALS | 0.712 | 0.408 | 0.237 [0.230, 0.241] |
| Two-tower | 0.717 | 0.441 | 0.264 [0.258, 0.269] |
| Two-tower + LambdaMART ranker | 0.717 | 0.500 | 0.336 [0.329, 0.343] |
| ALS + LambdaMART ranker | 0.712 | 0.485 | 0.326 [0.320, 0.332] |

The ranker lifts NDCG@10 over two-tower order by 27.1% [+25.9%, +28.8%],
against 11% on synthetic data: real shoppers return to products they viewed
earlier, and the synthetic generator does not model that. Tuning settings
alone left the two-tower model 7.8% behind ALS on Recall@100. A diagnosis
showed it missed items already in the user's history and lost more as
histories grew, so the user tower now learns a weight per history position
and pools history as item-tower vectors with a residual
([ADR 0030](docs/adr/0030-user-tower-options.md)). It is now level with ALS
on Recall@100 (+0.6% [+0.0%, +1.1%]) and ahead on NDCG@10, but the gate
requiring a 10% lead over ALS still fails. I kept the gate and report the
failure. With the earlier model the ranker scored 4.6% higher over ALS
candidates; with this one it scores 2.9% higher over two-tower candidates,
by the same rule fixed before the run. Serving can use either source
(`RANKER_CANDIDATE_SOURCE`), and ALS costs about 0.3 ms more per request. An
optional re-ranking pass trades a little NDCG for category variety: at the
decays chosen on validation, one per candidate source, it raises top-10
category diversity by 27–28% for 0.4–0.5% NDCG@10 ([ADR 0018](docs/adr/0018-category-diversity.md)). The subset covers engaged
visitors and the most-viewed 1.8% of items only.

### Synthetic data

The numbers below come from the synthetic dataset that ships with the repo
(500 users, 400 items, 30 days, about 63,000 events). Synthetic data proves the
machinery works; it does not predict performance on real traffic.

**Retrieval quality**, test split (the last 15% of the time range, 807
requests). Full report: [`reports/retrieval.md`](reports/retrieval.md).

| Model | Recall@100 | Recall@10 | NDCG@10 |
|---|---:|---:|---:|
| Global popularity | 0.796 | 0.368 | 0.202 |
| ALS | 0.812 | 0.569 | 0.426 |
| Two-tower | 0.903 | 0.618 | 0.445 |

Two-tower improves Recall@100 by 13.6% over the best popularity baseline and
11.3% over ALS. Across three training seeds it scored 0.910, 0.917 and 0.913.
The HNSW index returns 99.9% of the exact top 100.

**Ranking quality**, same test split. Full report:
[`reports/ranking.md`](reports/ranking.md).

| Order | NDCG@10 (95% CI) | Recall@10 | MRR |
|---|---|---:|---:|
| Two-tower | 0.445 [0.419, 0.474] | 0.618 | 0.403 |
| LambdaMART ranker, frozen features | 0.497 [0.467, 0.524] | 0.684 | 0.449 |
| LambdaMART ranker, point-in-time features | 0.495 [0.465, 0.523] | 0.682 | 0.448 |

The served ranker trains on features replayed to each request, as the online
store serves them. It lifts NDCG@10 by 11.4%, with a paired bootstrap interval
of [+8.2%, +14.9%]; across three seeds it lifts by 11.4–12.1%. Trained on
shuffled labels the ranker collapses to 0.02, so the gain comes from the
labels and not from a leaking feature. Calibrated probabilities have an
expected calibration error of 0.011 over each top 10.

**Online features.** Replayed online features equal the offline ones to
3.5e-15 relative at sampled requests, and Redis written in random order
equals in-order writes to 2.5e-12. Reading a user from Redis takes 0.3 ms at
the median. On this synthetic data, fresher features do not change ranking
quality, because synthetic users and items do not change over time; see
[Online features](docs/features.md) for the measurement.

**Serving latency**, one uvicorn worker pinned to one core, the load generator
pinned to another, 200 requests per second open-loop for 20 seconds, request
logging on:

| Configuration | p99 |
|---|---:|
| Popularity only, result cache on | 8.1–10.6 ms |
| Two-tower retrieval, result cache off | 9.1–11.3 ms |
| Retrieval plus LambdaMART ranker, result cache off | 11.0–13.6 ms |
| Ranker step alone (retrieval, features, prediction) | 3.1 ms |

With Redis unreachable the circuit breaker opens after five failures and
the service keeps answering with no errors; see [Serving](docs/serving.md).

Newly published artifacts are picked up without a restart: a candidate is
built and smoke-tested in the background and swapped in with one assignment,
or refused while the current models keep serving
([Serving](docs/serving.md#hot-reload)). Optionally, a candidate first ranks a
sample of live requests in the shadow and serves only if its lists and scores
stay close to the current model's; on RetailRocket this caught a ranker
trained without the catalog, whose validation NDCG matched the serving
model's. After a swap, the new models serve on probation with the old ones kept
in memory: a ranker that overloaded the worker was rolled back 5 to 7 seconds
after it went live. Artifacts can also come from an S3-compatible bucket,
stored once by content hash and pulled by a sidecar, so all of this works in
Kubernetes without rebuilding the image.

Because it fails open, a stale feature store or a ranker fed the wrong inputs
raises no errors either. Freshness gauges and a writer heartbeat cover the
first, and PSI of every ranker feature and score against a reference stored
with the ranker covers the second, with Prometheus alert rules for both. In a
RetailRocket replay, no healthy test-split day crossed the drift thresholds,
and a stopped feature writer crossed them in the first daily window
([Monitoring](docs/monitoring.md)). Grafana in Docker Compose comes with three
dashboards, for serving, features and drift, and releases, generated from code
and checked against the metrics the service exports.

Click-through and conversion of served lists are counted per model version,
online by the feature writer and offline by a report that joins impressions to
the request log, with intervals clustered by user. On simulated traffic with
known rates the intervals covered the truth 93.6% to 95.4% of the time, where
intervals that ignore repeat users covered it 77% to 82% of the time. A live run also
measured how far a before-and-after comparison of two versions can mislead
([Monitoring](docs/monitoring.md#outcomes)). Much of that came from crediting
each click to the latest list that showed the item. Clicks that carry their
list's `request_id` are now credited to that list, in training labels and
monitoring alike: with every click tagged, a planted +8.5-point change measured
+9.7 [6.9, 12.5], where last-touch alone gave +30.4.

New models can then be tested on users. A canary serves pinned versions to a
hashed share of users, the same on every replica, synced through object
storage, and an A/B analysis judges it against a plan written before it
started. In a live run with two replicas, both started the canary 94 ms apart,
no user was given different arms by the two, and promotion left no candidate
user on the old model. On simulated experiments the planned rule promoted a
candidate worse by the margin 0.5% of the time, and 9.0% when the results were
peeked at ten times ([Canaries and A/B tests](docs/experiments.md)). A
sequential plan can be judged at every look instead: with 20 looks it promoted
such a candidate 0.6% of the time, stopped one 8 points worse after a fifth of
the fixed plan's lists, and a scheduled job promotes or stops the canary on
its decision. In Kubernetes that job is a CronJob fed by request-log segments
and event files shipped to object storage; in a local run with two replicas,
all 4,900 logged lists arrived once each and the decision matched the one from
local files. Several experiments can run at once, in layers: experiments in a
layer share one control and never meet in a user, and layers overlap at
random. Experiments can vary serving settings as well as models.

## Quickstart

Requirements: Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync                      # dependencies, including PyTorch for training
make data                    # synthetic events -> data/events.jsonl
make popularity              # popularity artifact -> artifacts/popularity.json
make serve                   # API on http://localhost:8000
```

```bash
curl -s -X POST localhost:8000/v1/recommend \
  -H 'content-type: application/json' \
  -d '{"user_id": "u_000001", "k": 5}'
```

To run the full data and retrieval path and serve the two-tower model:

```bash
make pipeline                # ingest -> snapshot -> contracts -> baseline evaluation
make evaluate-retrieval      # ALS and two-tower vs popularity; fails if a gate fails
make retrieval               # train on the latest snapshot -> artifacts/retrieval
make evaluate-ranking        # LambdaMART vs two-tower order; fails if a gate fails
make ranker                  # train the ranker over artifacts/retrieval -> artifacts/ranker
make serve                   # now serves ranked two-tower candidates for known users
```

To serve current features, start the feature store and load it:

```bash
docker compose up -d features-redis
make features                # snapshot + events.jsonl -> Redis on :6380
RANKER_FEATURES_REDIS_URL=redis://localhost:6380/0 make serve
```

To rerun the real-data evaluation (about 1 GB download, about two hours on
two cores):

```bash
make retailrocket            # fetch + verify -> subset -> ingest -> three reports
```

On Linux, `uv sync` installs PyTorch from PyPI, which is the CUDA build (about
3 GB). It runs on CPU. The serving image does not include PyTorch at all.

## Documentation

| Document | What it covers |
|---|---|
| [Design](docs/DESIGN.md) | The problem, requirements, architecture, and how the pieces fit together |
| [Serving](docs/serving.md) | API contract, pipeline, fallback ladder, caching, deadlines, load shedding, hot reload, logging, latency methodology |
| [Data pipeline](docs/data-pipeline.md) | Event schema, ingestion guarantees, offline store, snapshots, contracts |
| [Evaluation](docs/evaluation.md) | Labels, splits, leakage controls, metrics, gates, reproducibility |
| [Real-data evaluation](docs/retailrocket.md) | RetailRocket: the subset, synthesized slates, results, what real data changed, cost |
| [Retrieval](docs/retrieval.md) | ALS, the two-tower model, hard negatives, the artifact format and HNSW serving |
| [Ranking](docs/ranking.md) | The LambdaMART ranker, its features, the leakage-safe training window, calibration and serving |
| [Online features](docs/features.md) | The Redis feature store, its counters, the writer, serving reads, parity and what fresh features changed |
| [Monitoring](docs/monitoring.md) | Freshness signals, PSI drift against the ranker's training reference, alert rules, the replay that set the thresholds, the Grafana dashboards, and outcome monitoring with attribution, intervals and their measured coverage |
| [Canaries and A/B tests](docs/experiments.md) | Serving a canary to hashed users on every replica, syncing it through object storage, fixed and sequential plans, the promotion job, and what was measured |
| [Operations](docs/operations.md) | Configuration, metrics, CI, local stack, failure handling |
| [Decision records](docs/adr/README.md) | Each significant choice, the alternatives I rejected, and the consequences |
| [Kubernetes](deploy/k8s/README.md) | Deploying the service to a cluster |

## Repository layout

```
src/ranker/
  common/      schemas, settings, JSON logging, Prometheus metrics
  data/        synthetic generator, RetailRocket converter, popularity builder
  ingestion/   validation, file and Kafka sources, runner, dead letters, contracts, outcome tracker
  offline/     Parquet store, content-addressed snapshots, outcome report, A/B analysis
  training/    labels and splits, baselines, ALS, two-tower, ranker training, metrics, evaluation
  retrieval/   user-tower inference, HNSW index, artifact loading (no PyTorch)
  ranking/     ranker features, feature state, artifact loading and scoring, drift reference
  online/      online feature store: event updates, memory and Redis backends
  serving/     API, middleware, pipeline, popularity store, cache, drift monitor, hot reload, canaries
  sync/        publishing artifacts to object storage, pulling them into a server, canary control
configs/       evaluation and training configs, hashed into every report
reports/       committed evaluation reports (synthetic at the top, RetailRocket in retailrocket/)
tests/         unit, integration and point-in-time tests
scripts/       load generator, code-rule checker, RetailRocket download, dashboard builder, outcome simulator
deploy/        Kubernetes manifests (overlays, and online-features, promotion, features-from-bucket and monitoring components), Prometheus config and alert rules, Grafana dashboards
docs/          design, component guides, decision records
```

## Code rules

Every class and function, and every non-empty module, has a docstring,
imports live at module level only, and every instance attribute is first set
in `__init__` or declared in the class body. `scripts/check_code_rules.py` and
ruff (`PLC0415`) enforce these in CI, and pylint runs clean with the settings in
`pyproject.toml`. Arguments an interface requires but an implementation does
not use are released with `del`. The places that deliberately catch
every exception (the fail-open Redis calls for the cache and the feature
store, the item feature refresh, the pipeline's retrieval and ranker
fallbacks, and the handler's last-resort fallback) carry an explicit pylint pragma.
Nothing under `ranker.serving`, `ranker.retrieval`, `ranker.ranking`,
`ranker.online` or `ranker.common` imports training or offline packages, which keeps PyTorch,
scikit-learn, DuckDB and pyarrow out of the serving image.

## History

- **Built:** May–June 2026 on a local machine, before this repository existed.
- **Published:** 27 November 2026. The history was reconstructed from the
  working tree at import, so timestamps are approximate and normalized —
  they are not a day-by-day record.
