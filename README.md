# realtime-ranker

A production-shaped real-time ranking and personalization service.

- Serving API: popularity ranking, fallback reporting, result cache with a
  circuit breaker, Prometheus metrics, load test.
- Ingestion from files or Kafka into a Parquet offline store, with
  content-addressed snapshots and data contracts.
- Time-based evaluation with reproducible metrics and promotion gates.
- Two-tower retrieval (PyTorch training, NumPy + HNSW serving) with an ALS
  baseline; users without history fall back to popularity.

The full design, including the decisions this repo is built to satisfy, is in
[`docs/DESIGN.md`](docs/DESIGN.md).

## Quickstart (no dataset required)

```bash
uv sync
make data          # synthetic events -> data/events.jsonl
make popularity    # -> artifacts/popularity.json
make serve         # http://localhost:8000
```

Then, in another shell:

```bash
curl -s -X POST http://localhost:8000/v1/recommend \
  -H "Content-Type: application/json" \
  -d '{"user_id":"u_000001","k":5}' | jq
```

```bash
make test          # unit + integration
make loadtest      # p50/p95/p99 against a running server
```

## With the real dataset (RetailRocket)

Download `events.csv` and `item_properties.csv` from Kaggle
(`retailrocket/ecommerce-dataset`), then:

```bash
uv run python -m ranker.data.retailrocket \
  --input path/to/events.csv \
  --item-properties path/to/item_properties.csv \
  --out data/events.jsonl \
  --catalog-out data/catalog.json
make popularity
```

RetailRocket has no impression log, so the converter synthesizes an impression
block around every view. That is a documented assumption — see
[`docs/DESIGN.md` §5.3](docs/DESIGN.md).

## API

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/healthz` | Liveness |
| `GET` | `/readyz` | Readiness; `503` until an artifact is loaded |
| `GET` | `/metrics` | Prometheus |
| `GET` | `/v1/model` | Model + artifact metadata |
| `POST` | `/v1/recommend` | Ranked recommendations |

```json
{
  "user_id": "u_000001",
  "context": { "surface": "home_feed", "device": "mobile", "locale": "en-US" },
  "k": 10,
  "exclude_items": ["i_000009"]
}
```

Every response carries `X-Request-ID`, `X-Latency-Ms`, `X-Cache`, and `X-Bucket`.
Degraded responses also carry `X-Fallback` and a `fallback_reason` in the body
(`topped_up`, `surface_only`, `locale_only`, `global`, `short_list`, `empty`,
`pipeline_error`, `deadline_exceeded`), counted in `ranker_fallback_total{reason}`.

## Serving performance

Single uvicorn worker pinned to one core, load generator on another, 200 RPS
open-loop for 20 s, request logging on:

| Check | Result |
|---|---|
| p99 latency (3 runs) | 8.1, 10.6, 9.0 ms (target < 20 ms) |
| Redis unreachable | Breaker opens after 5 failures; 0 errors, p99 8 ms |
| Pipeline exception | Global popularity, `fallback_reason=pipeline_error` |
| Request budget (`RANKER_REQUEST_TIMEOUT_MS`, 50) spent | Global popularity, `fallback_reason=deadline_exceeded`, not cached |
| More than `RANKER_MAX_INFLIGHT` (256) concurrent | `429` with `Retry-After: 1`, counted in `ranker_shed_total` |

One worker saturates at about 330 RPS; scale with workers or replicas.

Request logs are written by a background thread. Each line has a salted
`user_hash` (never the raw id), scored items, `candidate_count`, `cache_ms`
and `rank_ms`.

## Data pipeline and baselines

```bash
make pipeline    # data -> ingest -> snapshot -> contracts -> evaluate
```

```
events.jsonl ─┐                                         ┌─► contracts (CI gate)
              ├─► validate ─► dedupe ─► offline store ─► snapshot ─┤
Redpanda ─────┘       │       (Parquet, dt=…)   (sha256)  └─► labels + time splits ─► baselines ─► report
                      └─► dead letters
```

| Stage | Module | What it guarantees |
|---|---|---|
| Ingestion | `ranker.ingestion` | Schema `n`/`n-1`, impression contract, stable rejection reasons, dead letters; Kafka offsets committed only after the write (at-least-once) |
| Offline store | `ranker.offline.store` | Date-partitioned Parquet; batch files named by source position, so replays overwrite instead of duplicating |
| Snapshot | `ranker.offline.snapshot` | Deduplicated, sorted, content-addressed; training refuses a snapshot whose bytes changed |
| Contracts | `ranker.ingestion.contracts` | DESIGN.md §5.6 checks, non-zero exit on failure |
| Labels | `ranker.training.dataset` | Outcomes credited to the latest prior impression via an ASOF join, within a 24 h window; immature impressions dropped |
| Splits | `ranker.training.dataset` | Time-based train < val < test, plus a hashed cold-start user holdout |
| Evaluation | `ranker.training.evaluate` | Full-catalog retrieval and slate re-ranking metrics with bootstrap CIs; `--check` proves two runs are identical |

Kafka path, with the local stack running:

```bash
docker compose up -d redpanda
make kafka-produce && make kafka-ingest   # replay the file through Redpanda
make test-kafka                           # at-least-once + replay integration test
```

Baseline on synthetic data ([full report](reports/baseline.md), test split,
807 requests):

| Model | NDCG@10 | Recall@10 | Recall@100 | Rerank NDCG@10 |
|---|---:|---:|---:|---:|
| random | 0.008 | 0.020 | 0.254 | 0.426 |
| global popularity | 0.202 | 0.368 | 0.796 | 0.426 |
| context popularity (the serving model) | 0.203 | 0.376 | 0.765 | 0.440 |

Synthetic data; run the pipeline on RetailRocket for real-traffic numbers.
`context_popularity` is evaluated through the serving `RankingPipeline`.

## Retrieval

```bash
make evaluate-retrieval   # ALS and two-tower vs popularity; fails if a gate fails
make retrieval            # train on the latest snapshot -> artifacts/retrieval
```

| Component | Module | Notes |
|---|---|---|
| ALS | `ranker.training.als` | Implicit feedback; users folded in from history at request time |
| Two-tower | `ranker.training.two_tower` | Shared item-id embedding; user tower pools recent history + context; sampled softmax with logQ correction, in-batch and ANN-mined hard negatives |
| Artifact | `ranker.retrieval.artifact` | Item vectors, HNSW index (faiss), NumPy user-tower weights, user histories; SHA-256 per file, refused on mismatch |
| Serving | `ranker.retrieval.retriever` | No torch at serving time; user-tower parity with torch is checked at build (< 1e-5) |

Test split, synthetic data ([full report](reports/retrieval.md), 807 requests):

| Model | Recall@100 | Recall@10 | NDCG@10 |
|---|---:|---:|---:|
| global popularity | 0.796 | 0.368 | 0.202 |
| ALS | 0.812 | 0.569 | 0.426 |
| two-tower | 0.903 | 0.618 | 0.445 |

Serving with the artifact and the result cache disabled (same setup as above):
p99 9.5 and 9.7 ms at 200 RPS; retrieval plus ranking p99 1.2 ms.

Gates (Recall@100): ALS > popularity (+2.0%), two-tower ≥ +10% over popularity
(+13.6%) and over ALS (+11.3%). Two-tower Recall@100 across training seeds 1–3:
0.910, 0.917, 0.913. HNSW returns 99.9% of the exact top 100.

On Linux, `uv sync` installs PyTorch from PyPI (the CUDA build, about 3 GB);
it runs on CPU. The serving image does not include it.

When an artifact is present, the API serves `two_tower` candidates ranked by
retrieval score for users with stored history; others get popularity with
`fallback_reason=no_history`, and retrieval errors get `retrieval_error`.

## Local stack

```bash
docker compose up -d --build
```

Starts: API, Redis, Redpanda (Kafka-compatible), MinIO, MLflow, Prometheus
(`:9090`), Grafana (`:3000`).

## Cluster deploy

```bash
make deploy        # kubectl apply -k deploy/k8s
```

Manifests assume an image at `ghcr.io/yourorg/realtime-ranker:0.1.0` and an
artifact baked into the image. Production should pull artifacts from object
storage instead — noted in `deploy/k8s/README.md`.

## Layout

```
src/ranker/
  common/     schemas, config, logging, metrics
  data/       synthetic generator, RetailRocket converter, popularity builder
  ingestion/  validation, sources (file, Kafka), runner, dead letters, contracts
  offline/    Parquet store, content-addressed snapshots
  retrieval/  user tower inference, HNSW index, artifact (no torch)
  serving/    API, popularity store, cache + circuit breaker, pipeline
  training/   labels, splits, baselines, ALS, two-tower, metrics, evaluation
configs/      evaluation configs (hashed into every report)
reports/      evaluation reports
tests/        unit, integration, leakage
scripts/      load generator
deploy/       k8s, prometheus
```

## Code rules

1. **Every class and function has a docstring**: public and private functions,
   methods, `__init__`, properties, nested functions, Protocol methods, tests,
   fixtures and test doubles. One line is enough when it states what the code
   does or guarantees; add a short paragraph for ordering rules, invariants or
   failure modes.
2. **Imports at the top of the module only**, never inside a function or class.
   Module-level `if TYPE_CHECKING:` is fine. If a dependency is too heavy for an
   entry point, move the code to another module rather than importing lazily:
   nothing under `ranker.serving` or `ranker.common` may import from
   `ranker.ingestion`, `ranker.offline` or `ranker.training`, because the
   serving image does not install the `offline` dependency group.

Both are enforced in CI and `make lint` by `scripts/check_code_rules.py` and
ruff `PLC0415`.

## Design invariants

1. Impressions require `request_id` and `position` — enforced by the schema.
2. Impressions are never treated as negatives in the popularity signal.
3. The service is fail-open: cache problems degrade, they do not error.
4. `/readyz` is `503` when no artifact is loaded; `/healthz` stays `200`.
5. Serving and training share one event schema, versioned.
6. Models only see history through `Dataset.fit_events(cutoff)`; a fit that
   receives an event at or after its cutoff raises `LeakageError`.
7. Training reads snapshots by hash, never "the latest data".
