"""Prometheus metrics."""

from __future__ import annotations

from prometheus_client import Counter, Gauge, Histogram

REQUEST_COUNT = Counter(
    "ranker_requests_total",
    "HTTP requests handled",
    ["endpoint", "status"],
)

REQUEST_LATENCY = Histogram(
    "ranker_request_latency_seconds",
    "End-to-end server-side request latency",
    ["endpoint"],
    buckets=(0.005, 0.01, 0.015, 0.02, 0.03, 0.05, 0.075, 0.1, 0.25, 0.5, 1.0),
)

RECOMMEND_LATENCY = Histogram(
    "ranker_recommend_latency_seconds",
    "Time spent inside the ranking pipeline",
    buckets=(0.001, 0.002, 0.005, 0.01, 0.02, 0.03, 0.05, 0.1),
)

FALLBACK_COUNT = Counter(
    "ranker_fallback_total",
    "Responses served from a fallback path",
    ["reason"],
)

SHED_COUNT = Counter(
    "ranker_shed_total",
    "Requests rejected with 429 because too many were in flight",
)

CACHE_EVENTS = Counter(
    "ranker_cache_events_total",
    "Result cache lookups",
    ["result"],
)

ITEMS_RETURNED = Histogram(
    "ranker_items_returned",
    "Number of items in a successful response",
    buckets=(1, 2, 5, 10, 20, 50),
)

CACHE_ERRORS = Counter(
    "ranker_cache_errors_total",
    "Result cache calls that failed or were skipped by the breaker",
    ["op", "reason"],
)

CACHE_BREAKER_STATE = Gauge(
    "ranker_cache_breaker_state",
    "Circuit breaker state: 0 closed, 1 half-open, 2 open",
    ["breaker"],
)

INGEST_EVENTS = Counter(
    "ranker_ingest_events_total",
    "Events seen by ingestion, by outcome (accepted, duplicate, or a rejection reason)",
    ["result"],
)

INGEST_BATCHES = Counter("ranker_ingest_batches_total", "Batches written and committed")

INGEST_HEARTBEAT = Gauge(
    "ranker_ingest_heartbeat_timestamp_seconds",
    "Wall time ingestion last polled its source, whether or not messages arrived",
)

INGEST_COMMITTED = Gauge(
    "ranker_ingest_commit_timestamp_seconds",
    "Wall time ingestion last wrote a batch and committed its source position",
)

INGEST_NEWEST_EVENT = Gauge(
    "ranker_ingest_newest_event_timestamp_seconds",
    "Event time of the newest event ingestion has written to the offline store",
)

INGEST_FLUSH = Histogram(
    "ranker_ingest_flush_seconds",
    "Time to write a batch to the offline store, flush dead letters and commit",
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)

INGEST_LAG = Histogram(
    "ranker_ingest_lag_seconds",
    "Ingestion time minus event time (contract: p99 < 60 s for live traffic)",
    buckets=(0.5, 1, 5, 15, 30, 60, 300, 3600, 86_400, float("inf")),
)

FEATURE_ERRORS = Counter(
    "ranker_feature_errors_total",
    "Online feature store reads that failed or were skipped by the breaker",
    ["op", "reason"],
)

FEATURE_SOURCE = Counter(
    "ranker_feature_source_total",
    "Ranked requests by where their user features came from (online or artifact)",
    ["source"],
)

FEATURE_STATE_AGE = Gauge(
    "ranker_feature_state_age_seconds",
    "Seconds since the item features in use were read from the online store",
)

FEATURE_REFRESHED = Gauge(
    "ranker_feature_refresh_timestamp_seconds",
    "Wall time of the last successful read of item features from the online store",
)

FEATURE_WRITER_HEARTBEAT = Gauge(
    "ranker_feature_writer_heartbeat_timestamp_seconds",
    "Wall time of the feature writer's last heartbeat, as of the last item feature read",
)

FEATURE_NEWEST_EVENT = Gauge(
    "ranker_feature_newest_event_timestamp_seconds",
    "Event time of the newest event in the online store, as of the last item feature read",
)

ARTIFACT_DATA_TIME = Gauge(
    "ranker_artifact_data_timestamp_seconds",
    "Event time of the newest event a loaded artifact was built from",
    ["artifact"],
)

FEATURE_PSI = Gauge(
    "ranker_feature_psi",
    "PSI of a ranker feature over the last complete drift window against its training "
    "reference; kind is trending for features that drift by construction, else stable",
    ["feature", "kind"],
)

SCORE_PSI = Gauge(
    "ranker_score_psi",
    "PSI of calibrated ranker scores over the last complete drift window against training",
)

DRIFT_WINDOWS = Counter(
    "ranker_drift_windows_total",
    "Drift windows completed (PSI recomputed)",
)

RELOADS = Counter(
    "ranker_model_reloads_total",
    "Hot reload attempts on changed artifacts, by result (swapped, unchanged, rejected, failed)",
    ["result"],
)

RELOAD_DURATION = Gauge(
    "ranker_model_reload_duration_seconds",
    "Time the last reload attempt took to load and check its candidate",
)

MODEL_LOADED_AT = Gauge(
    "ranker_model_loaded_timestamp_seconds",
    "Wall time the serving models were loaded, at start-up or by the last reload",
)

SHADOW_REQUESTS = Counter(
    "ranker_shadow_requests_total",
    "Requests ranked by a shadow candidate after the served response was sent",
)

SHADOW_OVERLAP = Gauge(
    "ranker_shadow_overlap",
    "Mean share of served top-k items the current shadow candidate also ranked in its top k",
)

LOOP_LAG = Histogram(
    "ranker_event_loop_lag_seconds",
    "How late the event loop woke from a 50 ms sleep: the wait a new request would have",
    buckets=(0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5),
)

SYNC_RUNS = Counter(
    "ranker_sync_pulls_total",
    "Artifact pulls from object storage by kind and result (updated, unchanged, absent, failed)",
    ["kind", "result"],
)

SYNC_BYTES = Counter(
    "ranker_sync_bytes_total",
    "Bytes of pulled artifact files, downloaded or copied from a local version with the same hash",
    ["kind", "source"],
)

SYNC_SUCCESS = Gauge(
    "ranker_sync_success_timestamp_seconds",
    "Wall time of the last pull of a kind that did not fail",
    ["kind"],
)

SHIP_FILES = Counter(
    "ranker_ship_files_total",
    "Finished files shipped to object storage by stream and result (uploaded, failed)",
    ["stream", "result"],
)

SHIP_SUCCESS = Gauge(
    "ranker_ship_success_timestamp_seconds",
    "Wall time of the last shipping pass of a stream that uploaded every finished file",
    ["stream"],
)

SHIP_PENDING = Gauge(
    "ranker_ship_pending_files",
    "Finished files of a stream not yet shipped after the last pass",
    ["stream"],
)

MODEL_INFO = Gauge(
    "ranker_model_info",
    "1 for each component and version the serving pipeline uses",
    ["component", "version"],
)

OUTCOMES = Counter(
    "ranker_outcomes_total",
    "Impressions and lists by the model version that served them and outcome "
    "(shown, clicked, converted), counted by the feature writer from the event stream",
    ["model_version", "unit", "outcome"],
)

OUTCOME_EVICTIONS = Counter(
    "ranker_outcome_evictions_total",
    "Impressions or lists dropped from outcome tracking before their windows closed",
    ["unit"],
)

OUTCOME_ATTRIBUTION = Counter(
    "ranker_outcome_attribution_total",
    "Interactions by how their impression was found: list (by the request_id they carry), "
    "last_touch (untagged), fallback (tagged, but that list did not show the item), none",
    ["method"],
)

FEATURE_STORE_MEMORY = Gauge(
    "ranker_feature_store_memory_bytes",
    "Memory the online feature store's Redis uses, as of the feature writer's last heartbeat",
)

FEATURE_STORE_MAXMEMORY = Gauge(
    "ranker_feature_store_maxmemory_bytes",
    "The online feature store's Redis maxmemory, 0 if unlimited, as of the writer's last heartbeat",
)

WRITER_EVENTS = Counter(
    "ranker_feature_writer_events_total",
    "Events the feature writer read from the stream by result (applied, duplicate, rejected)",
    ["result"],
)

WRITER_RETRIES = Counter(
    "ranker_feature_writer_retries_total",
    "Store calls the feature writer retried after a connection or cluster error",
)

WRITER_REWINDS = Counter(
    "ranker_feature_writer_rewinds_total",
    "Replays of the recent stream after a primary of the feature store was replaced",
)

CANARY_CHANGES = Counter(
    "ranker_canary_changes_total",
    "Canary spec changes acted on by result (started, updated, stopped, rejected, failed)",
    ["result"],
)

CANARY_INFO = Gauge(
    "ranker_canary_info",
    "Each running experiment's share of users, per pinned kind and version or parameter",
    ["experiment", "component", "version"],
)

CANARY_REQUESTS = Counter(
    "ranker_canary_requests_total",
    "Recommend requests in each experiment, by arm and fallback reason (none if ranked)",
    ["experiment", "arm", "reason"],
)

CANARY_LATENCY = Histogram(
    "ranker_canary_latency_seconds",
    "Time inside the ranking pipeline for requests in each experiment, by arm",
    ["experiment", "arm"],
    buckets=(0.001, 0.002, 0.005, 0.01, 0.02, 0.03, 0.05, 0.1),
)
