# realtime-ranker

A production-shaped real-time ranking and personalization service.

- **P0 (current):** popularity baseline, serving API, caching, metrics, load test.
- **P1:** ingestion + offline store + time-based evaluation.
- **P2:** two-tower retrieval + ANN index.
- **P3:** LightGBM ranker + calibration.
- **P4:** online features + parity tests.
- **P5:** drift monitoring, runbooks, alerts.
- **P6:** shadow → canary → A/B.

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
artifact baked into the image (P0). Production should pull artifacts from object
storage instead — noted in `deploy/k8s/README.md`.

## Layout

```
src/ranker/
  common/     schemas, config, logging, metrics
  data/       synthetic generator, RetailRocket converter, popularity builder
  serving/    API, popularity store, cache, pipeline seam
tests/        unit + integration
scripts/      load generator
deploy/       k8s, prometheus
```

## Design invariants

1. Impressions require `request_id` and `position` — enforced by the schema.
2. Impressions are never treated as negatives in the popularity signal.
3. The service is fail-open: cache problems degrade, they do not error.
4. `/readyz` is `503` when no artifact is loaded; `/healthz` stays `200`.
5. Serving and training share one event schema, versioned.
