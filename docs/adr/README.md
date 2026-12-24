# Decision records

Each record captures one decision: the situation that forced it, what I chose,
the alternatives I rejected and why, and what the choice costs. They are
written at the time of the decision and amended rather than rewritten when
things change, so the reasoning stays visible.

| # | Decision | Status |
|---|---|---|
| [0001](0001-popularity-baseline-and-fallback.md) | Popularity as the first model and the permanent fallback | Accepted |
| [0002](0002-fastapi-and-asgi-middleware.md) | FastAPI with pure ASGI middleware | Accepted |
| [0003](0003-fail-open-cache-with-circuit-breaker.md) | A fail-open result cache behind a circuit breaker | Accepted |
| [0004](0004-at-least-once-ingestion.md) | At-least-once ingestion with idempotent writes | Accepted |
| [0005](0005-parquet-and-duckdb-offline-store.md) | Parquet and DuckDB for the offline store | Accepted |
| [0006](0006-content-addressed-snapshots.md) | Content-addressed snapshots | Accepted |
| [0007](0007-time-based-splits.md) | Time-based splits and a cold-start holdout | Accepted |
| [0008](0008-two-tower-pytorch-numpy.md) | Two-tower retrieval, trained in PyTorch, served in NumPy | Accepted |
| [0009](0009-faiss-hnsw.md) | faiss HNSW for nearest-neighbour search | Accepted |
| [0010](0010-promotion-gates.md) | Promotion gates in configuration | Accepted |
| [0011](0011-queued-request-logging.md) | Request logging off the request path | Accepted |
| [0012](0012-lambdamart-ranker.md) | A calibrated LambdaMART ranker over retrieval candidates | Accepted |
| [0013](0013-online-feature-store.md) | An online feature store in Redis with reference-time counters | Accepted |
| [0014](0014-retailrocket-subset-and-synthetic-slates.md) | Real-data evaluation on a filtered RetailRocket subset with synthesized slates | Accepted |
| [0015](0015-tuning-on-the-retailrocket-validation-split.md) | Tuning on the RetailRocket validation split with a selection rule fixed in advance | Accepted |
| [0016](0016-ranker-over-als-candidates.md) | The ranker re-orders ALS candidates on RetailRocket | Superseded by [0030](0030-user-tower-options.md) |
| [0017](0017-als-candidates-in-serving.md) | ALS candidates in serving, chosen per deployment with a load-time fallback | Accepted |
| [0018](0018-category-diversity.md) | Category diversity as a greedy decay on calibrated probabilities | Accepted |
| [0019](0019-freshness-and-drift-monitoring.md) | Freshness timestamps and in-process PSI drift with alert rules | Accepted |
| [0020](0020-hot-reload.md) | Hot reload by polling, with a settle period, checks and one-assignment swaps | Accepted |
| [0021](0021-shadow-trials.md) | Shadow trials that gate a reloaded model on live traffic | Accepted |
| [0022](0022-probation-and-rollback.md) | Probation with automatic rollback, judged on request outcomes and event-loop lag | Accepted |
| [0023](0023-artifacts-from-object-storage.md) | Artifacts from object storage, content-addressed, pulled by a sidecar | Accepted |
| [0024](0024-dashboards-as-code.md) | Grafana dashboards generated from code and provisioned read-only | Accepted |
| [0025](0025-outcome-monitoring.md) | Outcome monitoring: last-touch counts in the feature writer and a report joined to the request log | Accepted |
| [0026](0026-canaries-and-ab-tests.md) | Canaries by hashed user, synced as a spec file, judged by a fixed-horizon plan | Accepted |
| [0027](0027-click-attribution-by-list.md) | Outcomes credited to the list a click names, last-touch otherwise | Accepted |
| [0028](0028-sequential-plans-and-promotion-job.md) | Sequential plans with a confidence sequence, and a promotion job | Accepted |
| [0029](0029-experiment-layers.md) | Concurrent experiments in layers, with serving parameters | Accepted |
| [0030](0030-user-tower-options.md) | Position-weighted, item-space history in the user tower | Accepted |
| [0031](0031-online-features-in-kubernetes.md) | The online feature store in Kubernetes: one persistent Redis, one writer, replay into an empty store | Accepted |
| [0032](0032-scheduled-promotion.md) | Scheduled promotion: request-log segments and event files shipped to the bucket, judged by a CronJob | Accepted |
| [0033](0033-redis-cluster-layout.md) | A feature-store layout for Redis Cluster: hash-tagged users, item shards, two scripts per event | Accepted |
| [0034](0034-fill-the-feature-store-from-the-bucket.md) | Fill an empty feature store from the event files in the bucket, and only an empty one | Accepted |
| [0035](0035-attention-and-property-tokens.md) | Attention over history and property tokens: built, measured, not adopted | Accepted |
| [0036](0036-compacted-event-copy.md) | A compacted copy of the shipped event files, by watermark | Accepted |
| [0037](0037-scraping-sidecars-in-kubernetes.md) | Scraping sidecar metrics in Kubernetes by port name | Accepted |
| [0038](0038-feature-writer-through-failover.md) | The feature writer retries through a failover and replays the stream when a primary is replaced | Accepted |
| [0039](0039-als-inputs-and-interest-vectors.md) | ALS factors as item-tower inputs and several vectors per user: built, measured, not adopted | Accepted |
