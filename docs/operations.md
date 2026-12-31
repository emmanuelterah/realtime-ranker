# Operations

How to run the system, what it reports about itself, what CI checks, and what
happens when each dependency fails.

## Running locally

```bash
uv sync                  # all dependency groups: dev, offline, train
make data popularity     # synthetic data and the popularity artifact
make serve               # API with auto-reload on :8000
make loadtest            # 200 RPS for 15 s against the running API
```

`make bootstrap` creates whichever of the synthetic events, popularity artifact
and offline snapshot are missing without overwriting existing ones. `make
docker-up` runs it before Compose, and the Compose `bootstrap` service does the
same inside the stack, so a clean checkout starts without manual data setup.

`docker compose up -d --build` starts the API with the services around it:

| Service | Port | Used by |
|---|---|---|
| Bootstrap | — | One-shot: creates missing synthetic events, catalog, popularity artifact and offline snapshot before the API, writer and ingester start |
| API | 8000 | — |
| Redis 7.4 | 6379 | Result cache (`allkeys-lru`, 512 MB, no persistence) |
| Redis 7.4 (`features-redis`) | 6380 | Online feature store (`noeviction`, append-only file) |
| Ingester | 9102 | Follows the event topic into the offline store (`./data/offline`); serves ingestion metrics ([Data pipeline](data-pipeline.md#metrics-and-alerts)) |
| Feature writer | 9101 | Loads the latest snapshot into the feature store, then follows the event topic; serves event and outcome metrics ([Monitoring](monitoring.md#outcomes)) |
| Redpanda 24.3 | 19092 | Kafka-compatible event stream |
| MinIO | 9000, 9001 | Object storage, reserved for artifacts and snapshots |
| MLflow 2.17 | 5000 | Experiment tracking, reserved for training runs |
| Prometheus 3.1 | 9090 | Scrapes the API, the feature writer and the ingester every 5 s |
| Grafana 11.4 | 3000 | Serving, features-and-drift and releases dashboards, provisioned from `deploy/grafana/` ([Monitoring](monitoring.md#dashboards)) |

The compose API waits for Redis to be healthy and reports healthy itself only
once `/readyz` returns 200.

## Dependency groups

| Group | Contents | Installed in |
|---|---|---|
| core | FastAPI, uvicorn, pydantic, redis, prometheus-client, NumPy, faiss-cpu, LightGBM | everywhere, including the image |
| `dev` | pytest, ruff, mypy, pylint, httpx | development, CI |
| `offline` | pyarrow, DuckDB, confluent-kafka, tzdata (Windows has no system time-zone database) | development, CI, data jobs, the `jobs` image |
| `train` | PyTorch, scikit-learn | development, CI, training jobs |
| `sync` | boto3 | development, CI, the `sync` image |

The Dockerfile runs `uv sync --frozen --no-default-groups`, so the image gets
only the core group, and the runtime stage installs `libgomp1`, the OpenMP
library LightGBM links against. On Linux, PyTorch from PyPI is the CUDA build, about
3 GB; it runs on CPU, and it never reaches the image.

A second target, `docker build --target jobs`, installs the core and offline
groups for the feature writer, which needs DuckDB and the Kafka client. A third,
`--target sync`, installs the core and sync groups for the artifact puller
([Serving](serving.md#where-artifacts-come-from)).

## Make targets

| Target | Does |
|---|---|
| `setup` | `uv sync` |
| `data` | Synthetic events to `data/events.jsonl` |
| `popularity` | Popularity artifact from the events file |
| `bootstrap` | Create missing synthetic events, popularity artifact and offline snapshot |
| `serve` | API with reload |
| `test`, `test-fast` | Full suite; the suite without slow tests |
| `lint` | ruff, pylint and the code-rule checker |
| `type` | mypy |
| `alerts` | promtool unit tests of the alert rules and a syntax check of every dashboard query, in the Prometheus image (needs Docker) |
| `dashboards` | Regenerate the Grafana dashboards from `scripts/build_dashboards.py` |
| `promote` | The promotion job as a dry run: judge the running canary by `PLAN` and say what it would do (`--apply` acts) |
| `abtest` | Judge a canary against its plan: `PLAN=plans/x.json`, events and `SERVE_LOG` as for `outcomes` ([Canaries and A/B tests](experiments.md)) |
| `outcomes` | Click-through and conversion per model version from the offline store and the API request log in `SERVE_LOG` (default `logs/api.jsonl`, for example from `docker compose logs --no-log-prefix api`) |
| `loadtest` | Open-loop load test |
| `ingest`, `snapshot`, `contracts`, `evaluate` | The data pipeline, one step each |
| `pipeline` | `data` through `evaluate` |
| `evaluate-retrieval` | ALS and two-tower evaluation with gates |
| `retrieval` | Build the two-tower artifact |
| `evaluate-ranking` | Ranker evaluation with NDCG@10 and ECE gates |
| `ranker` | Build the retrieval artifact, then the ranker artifact over it |
| `als` | Build the ALS candidate artifact, with an exact serving-parity check |
| `ranker-als` | Build the ALS artifact, then a ranker over ALS candidates into `artifacts/ranker_als` |
| `retailrocket-diverse` | Validation diversity sweeps for both rankers, then the test-split evaluation with and without diversity, and seeds 1 and 2 |
| `retailrocket-drift` | Feature and score PSI by day on RetailRocket, with the online store healthy or stopped; sets the drift thresholds |
| `ranker-rounds` | Validation NDCG@10 by tree count, for choosing the ranker's tree count |
| `features` | Load the latest snapshot and `events.jsonl` into the feature store on port 6380 |
| `test-redis` | Feature store integration test against `features-redis` |
| `kafka-produce`, `kafka-ingest`, `test-kafka` | The Kafka path |
| `docker-up`, `docker-down` | Local stack |
| `deploy` | `kubectl apply -k deploy/k8s` |

## Metrics

| Metric | Type | Labels | Meaning |
|---|---|---|---|
| `ranker_requests_total` | counter | `endpoint`, `status` | HTTP requests by route template and status |
| `ranker_request_latency_seconds` | histogram | `endpoint` | Server time per request |
| `ranker_recommend_latency_seconds` | histogram | — | Time inside the recommend handler |
| `ranker_items_returned` | histogram | — | Items per response |
| `ranker_fallback_total` | counter | `reason` | Degraded responses by reason |
| `ranker_shed_total` | counter | — | Requests rejected with 429 |
| `ranker_cache_events_total` | counter | `result` | Cache hits and misses |
| `ranker_cache_errors_total` | counter | `op`, `reason` | Cache failures, including calls skipped by the open breaker |
| `ranker_cache_breaker_state` | gauge | `breaker` | 0 closed, 1 half-open, 2 open; `redis` for the cache, `features` for the feature store |
| `ranker_feature_errors_total` | counter | `op`, `reason` | Feature store reads that failed or were skipped by the breaker |
| `ranker_feature_source_total` | counter | `source` | Requests whose user features came from `online` or `artifact` |
| `ranker_feature_state_age_seconds` | gauge | — | Age of the item aggregates in use, updated by the refresh loop |
| `ranker_feature_refresh_timestamp_seconds` | gauge | — | When this replica last read item features |
| `ranker_feature_writer_heartbeat_timestamp_seconds` | gauge | — | The feature writer's last heartbeat, as of the last item read |
| `ranker_feature_newest_event_timestamp_seconds` | gauge | — | Event time of the newest event in the online store, as of the last item read |
| `ranker_artifact_data_timestamp_seconds` | gauge | `artifact` | Newest event behind the loaded `popularity`, `retrieval` and `ranker` artifacts |
| `ranker_feature_psi` | gauge | `feature`, `kind` | PSI of a ranker feature in the last closed drift window; `kind` is `stable` or `trending` |
| `ranker_score_psi` | gauge | — | PSI of calibrated ranker scores in the last closed drift window |
| `ranker_drift_windows_total` | counter | — | Drift windows closed |
| `ranker_model_reloads_total` | counter | `result` | Hot reload attempts on changed artifacts: `swapped`, `unchanged`, `rejected`, `failed` |
| `ranker_model_reload_duration_seconds` | gauge | — | Load and check time of the last attempt |
| `ranker_model_loaded_timestamp_seconds` | gauge | — | When the serving models were loaded, at start-up or by the last reload |
| `ranker_shadow_requests_total` | counter | — | Requests ranked again by a shadow candidate |
| `ranker_shadow_overlap` | gauge | — | Mean top-k overlap of the running shadow trial |
| `ranker_event_loop_lag_seconds` | histogram | — | How late the event loop woke from a 50 ms sleep (sampled while hot reload has probation on) |
| `ranker_sync_pulls_total` | counter | `kind`, `result` | Artifact pulls by the sync sidecar: `updated`, `unchanged`, `absent`, `failed` |
| `ranker_sync_bytes_total` | counter | `kind`, `source` | Bytes of pulled files, `downloaded` or `reused` from a local version |
| `ranker_sync_success_timestamp_seconds` | gauge | `kind` | Last pull of a kind that did not fail |
| `ranker_model_info` | gauge | `component`, `version` | 1 for each version the serving pipeline uses |
| `ranker_outcomes_total` | counter | `model_version`, `unit`, `outcome` | Feature writer: impressions and lists `shown`, `clicked` and `converted`, by the version that served them |
| `ranker_outcome_evictions_total` | counter | `unit` | Feature writer: tracked impressions or lists dropped at the cap before their windows closed |
| `ranker_feature_writer_events_total` | counter | `result` | Feature writer: events `applied`, `duplicate` or `rejected` |
| `ranker_canary_changes_total` | counter | `result` | Canary spec changes acted on: `started`, `updated`, `stopped`, `rejected`, `failed` |
| `ranker_canary_info` | gauge | `experiment`, `component`, `version` | Each running experiment's share, per pinned kind and version, or `param:<name>` and value |
| `ranker_canary_requests_total` | counter | `experiment`, `arm`, `reason` | Recommend requests in each experiment, by arm and fallback reason (`none` if ranked) |
| `ranker_canary_latency_seconds` | histogram | `experiment`, `arm` | Pipeline time of requests in each experiment, by arm |
| `ranker_ingest_events_total` | counter | `result` | Accepted, duplicate, or a rejection reason |
| `ranker_ingest_batches_total` | counter | — | Batches written and committed |
| `ranker_ingest_lag_seconds` | histogram | — | Ingestion time minus event time |
| `ranker_ingest_flush_seconds` | histogram | — | Writing a batch, flushing dead letters and committing |
| `ranker_ingest_heartbeat_timestamp_seconds` | gauge | — | When ingestion last polled its source |
| `ranker_ingest_commit_timestamp_seconds` | gauge | — | When ingestion last wrote and committed a batch |
| `ranker_ingest_newest_event_timestamp_seconds` | gauge | — | Event time of the newest event written to the offline store |

Route templates rather than raw paths keep label cardinality bounded, and the
outcome counters label at most 20 versions, counting the rest as `other`.
Prometheus scrapes the API, the feature writer and the ingester (each with
`--metrics-port`) and, with object storage, the sync sidecar. In Kubernetes
the shippers and the sync sidecar sit in the same pods as the API and the
ingester, on ports of their own, and need the scrape jobs or the PodMonitor in
the [deployment guide](../deploy/k8s/README.md#monitoring).

## Alerts

`deploy/prometheus/alerts.yml` holds the rules, loaded by the Prometheus in
Docker Compose: freshness (writer heartbeat, item refresh, newest event,
artifact age), drift (feature and score PSI), and service health (any
`ranker_error`, fallback rate above 10%, an open breaker, p99 above the 50 ms
budget, a refused reload, a rollback), outcomes (impressions no longer
arriving), canaries (the candidate arm degrading against control), and
ingestion (stopped, rejecting, lagging).
[Monitoring](monitoring.md) explains each signal, the thresholds and
the replay that measured them. `make alerts` runs the promtool tests in
`deploy/prometheus/alerts_test.yml`.

## Logs

Every line is a JSON object with `ts`, `level`, `logger` and `msg`, plus
structured fields. Records are queued by the calling thread and written by a
background thread. The per-request `recommend` line is described in the
[serving guide](serving.md#request-log).

## CI

`.github/workflows/ci.yml` runs four jobs.

| Job | Checks |
|---|---|
| `test` | ruff, pylint, the code-rule checker, mypy, the promtool alert-rule tests, the full test suite with a Redis service for the feature store test, then a smoke test that builds an artifact, starts the API and calls it |
| `data-pipeline` | Ingest, snapshot, contracts, baseline evaluation with `--check`, retrieval and ranking evaluations with gates and `--check`, the retrieval artifact build with its parity check, the ranker artifact build with its reload check, then a feature store bootstrap, a full replay that must apply zero events, and an API start that must load item features from it; reports uploaded |
| `kafka` | Starts Redpanda and runs the Kafka integration test |
| `image` | Builds the serving image, starts it, and checks `/readyz` and a recommendation; builds the `jobs` and `sync` images and runs them |

The code-rule checker (`scripts/check_code_rules.py`) fails on any class or
function without a docstring, on any import that is not at module level, and
on any instance attribute a method sets before `__init__` sets it or the class
body declares it. Pylint's own check for that accepts attributes set in a
method that `__init__` calls, so it let one through.

## When things fail

| Failure | What the service does | What you see |
|---|---|---|
| Redis down or slow | Breaker opens after 5 failures; Redis is skipped; one probe every 10 s | `ranker_cache_breaker_state` 2, `ranker_cache_errors_total`; latency unchanged |
| Candidate artifact of the configured source missing or corrupt | Loads the other source and its ranker if present | Warning `serving the fallback candidate source`; `/v1/model` `retrieval.source` differs from `configured_source` |
| Both candidate artifacts missing or corrupt | Serves popularity for everyone | `/v1/model` shows `retrieval: null`; error log naming the file |
| Retriever raises | Popularity for that request, not cached | `fallback_reason=retrieval_error` |
| Ranker artifact missing, corrupt, or built for another candidate source or version | Refuses it, serves retrieval order | Error log naming the reason; `/v1/model` shows `ranker: null` |
| Ranker raises | Retrieval order for that request, not cached | `fallback_reason=ranker_error` |
| Feature store down or slow | User reads time out after 5 ms; breaker opens after 5 failures; artifact features are used; item aggregates keep their last refresh | `ranker_feature_source_total{source="artifact"}`, `ranker_feature_errors_total`, `ranker_feature_state_age_seconds` growing |
| Feature writer stopped | Features stop moving; serving is unaffected | `FeatureWriterDown` pages within about five minutes; `ranker_feature_psi` crosses the drift threshold in the next daily window. A restart resumes from committed offsets |
| Feature store full | Redis refuses writes; the writer exits without committing and restarts until memory is raised, then replays the refused batch; serving is unaffected | `FeatureStoreMemoryHigh` from 85%, then `FeatureWriterDown`; writer log `command not allowed when used memory > 'maxmemory'` |
| Feature store pod restarted or rescheduled | Reloads its append-only file (2.5 s for 235 MB); requests use artifact features meanwhile; a killed pod loses no acknowledged write, a crashed node up to about a second of them, which are not replayed | `ranker_feature_errors_total`, `ranker_feature_source_total{source="artifact"}` while it is down |
| Feature store written by the earlier single-instance layout | The writer exits and serving uses artifact features | `StoreLayoutError` in the writer's and the API's logs; rebuild under a new `RANKER_FEATURES_PREFIX` |
| Feature store volume lost | The writer finds the store empty and replays the topic from its oldest retained event | Writer log `feature store is empty; replaying the topic from the start` |
| Producer stopped, writer alive | Features stop moving; serving is unaffected | `FeatureEventsStale` after the newest event is 90 minutes old |
| Ranker inputs change meaning (upstream bug, new client values, retrain mismatch) | Ranks with them | `RankerFeatureDrift` naming the feature, or `RankerScoreDrift`, after the window closes |
| A broken or incomplete artifact published while serving | Hot reload refuses it and keeps serving the current models; the same publish is not retried | `ModelReloadRefused`; `/v1/model` `reload.last_error`; error log `model reload refused` |
| A model that loads and answers but behaves differently (with shadow trials on) | Its shadow trial fails and the current models keep serving | `ModelReloadRefused`; `reload.last_error` names the measure that failed |
| Object storage unreachable, or a blob that fails its checksum | The sidecar keeps the last pulled version and retries every interval; a pod that cannot pull at start stays in its init container | `ArtifactSyncFailing` after 10 minutes; sidecar log `artifact pull failed` |
| A swapped-in model that errors, degrades or overloads the worker | Probation swaps the previous models back, within seconds for an overloaded worker | `ModelRolledBack`; `reload.last_error`; error log `models rolled back` |
| Object storage unreachable for the shippers | Request-log segments and event files wait on the pods' volumes and are retried every 30 s; serving is unaffected; the promotion job judges without the unshipped files | `ShippingFailing` after 15 minutes; shipper log `ship failed`; `ranker_ship_pending_files` |
| Promotion plan does not match the running experiment | The scheduled job refuses, changes nothing and fails its Job | Failed `promotion` Job; record with `"decision": "refused"` under `logs/decisions/` |
| Little budget left after retrieval | Retrieval order, not cached | `fallback_reason=ranker_skipped` |
| Ranking raises | Global popularity, not cached | `fallback_reason=pipeline_error` |
| Process saturated | Requests over budget skip ranking; above 256 in flight get 429 | `deadline_exceeded`, `ranker_shed_total` |
| Popularity artifact missing | Unready (503), or refuses to start if required | `/readyz` reason |
| Malformed events | Dead-lettered with a reason; ingestion continues | `ranker_ingest_events_total{result=…}`, dead-letter file or topic |
| Ingestion crash mid-batch | Batch redelivered on restart; files overwritten, not duplicated | Same snapshot hash after recovery |
| Snapshot altered on disk | Evaluation and training refuse it | `snapshot … is corrupt` |
| A model misses a gate | Evaluation exits 1; CI fails | Gate table in the report |
