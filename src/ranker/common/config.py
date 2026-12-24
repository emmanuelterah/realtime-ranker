"""Service configuration."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Settings read from ``RANKER_*`` environment variables and ``.env``."""

    model_config = SettingsConfigDict(
        env_prefix="RANKER_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    service_name: str = "ranker"
    model_version: str = "popularity-0.1.0"
    log_level: str = "INFO"

    popularity_path: Path = Path("artifacts/popularity.json")
    allow_missing_artifact: bool = True

    # Empty disables Redis.
    redis_url: str = ""
    cache_ttl_s: int = 300
    cache_max_entries: int = 10_000
    redis_timeout_ms: int = 10
    breaker_failure_threshold: int = 5
    breaker_reset_s: float = 10.0

    # Which model supplies the ranker's candidates. If its artifact is missing or
    # invalid, the other source is loaded instead; with neither, popularity only.
    candidate_source: Literal["two_tower", "als"] = "two_tower"
    # Two-tower and ALS artifact roots (each with a LATEST pointer).
    retrieval_dir: Path = Path("artifacts/retrieval")
    als_dir: Path = Path("artifacts/als")
    retrieval_candidates: int = 100
    retrieval_ef_search: int = 128
    retrieval_history_len: int = 20

    # Ranker artifact roots (each with a LATEST pointer), one per candidate source; the
    # one matching the source being served is loaded. Missing means retrieval order.
    ranker_dir: Path = Path("artifacts/ranker")
    als_ranker_dir: Path = Path("artifacts/ranker_als")
    # Category diversification of the ranker's order, in (0, 1]; 1.0 is off. Empty uses
    # the decay recorded in the ranker artifact.
    category_decay: float | None = None
    # Ranking is skipped when less than this much of the request budget remains.
    ranker_budget_ms: int = 15
    # Drift: PSI of ranker inputs and scores over consecutive windows of this many seconds
    # (0 turns it off). A window with fewer sampled requests than the minimum is dropped;
    # one ranked request in ``drift_sample_every`` is sampled.
    drift_window_s: float = 86_400.0
    drift_min_requests: int = 100
    drift_sample_every: int = 1

    # Canary spec (``ranker.common.canary``): when the file exists, a share of users is
    # served by pinned candidate versions. Checked with the artifacts by hot reload.
    canary_path: Path = Path("artifacts/canary.json")

    # Seconds between checks for newly published artifacts; 0 turns hot reload off.
    reload_interval_s: float = 30.0
    # Shadow scoring of a reloaded candidate before it serves: the number of requests it
    # must rank (0 swaps without a trial), one in ``shadow_sample_every`` offered, and the
    # bounds it must meet. A trial short of requests after the timeout fails.
    shadow_requests: int = 0
    shadow_sample_every: int = 4
    shadow_min_overlap: float = 0.5
    shadow_max_score_psi: float = 0.25
    shadow_max_error_rate: float = 0.0
    shadow_max_p99_ms: float = 50.0
    shadow_timeout_s: float = 3600.0
    # Probation after a reload swaps in new models: for ``rollback_probation_s`` seconds
    # (0 turns it off) their freshly ranked requests are compared with the last
    # ``rollback_baseline_requests`` of the models they replaced, and those are swapped
    # back if, after ``rollback_min_requests``, a guardrail is breached. Event-loop lag,
    # sampled every 50 ms, is compared before and after the swap the same way, from
    # ``rollback_lag_after_s`` on without waiting for the minimum requests.
    rollback_probation_s: float = 300.0
    rollback_min_requests: int = 500
    rollback_max_error_rate: float = 0.01
    rollback_max_degraded_increase: float = 0.05
    rollback_max_p99_ratio: float = 2.0
    rollback_min_p99_ms: float = 50.0
    rollback_min_lag_ms: float = 100.0
    rollback_lag_after_s: float = 5.0
    rollback_baseline_requests: int = 2000

    # Online feature store. Empty means features and history come from the artifacts.
    features_redis_url: str = ""
    # The URL names one node of a Redis Cluster rather than a single instance.
    features_redis_cluster: bool = False
    # Item shards of a new store; spread over a cluster's nodes by their hash tags.
    features_item_shards: int = 256
    features_prefix: str = "feat"
    features_timeout_ms: int = 5
    # Seconds between reads of every item aggregate from the store.
    features_refresh_s: float = 30.0
    # Port of the feature writer's metrics endpoint; 0 turns it off.
    features_metrics_port: int = 0
    # How long the writer remembers an event id to drop redeliveries; nearly all of the
    # store's memory is these markers.
    features_dedupe_ttl_s: int = 7 * 86_400
    # The writer's Redis socket timeout: a call to a node that stopped answering fails
    # after this long, and is retried, instead of waiting for the node.
    features_write_timeout_s: float = 5.0
    # How long the writer retries a write that fails on a connection or cluster error,
    # as during a failover, before it exits.
    features_retry_s: float = 120.0
    # How far back the writer replays the stream when a primary of the store is replaced,
    # to restore writes the old primary acknowledged but had not replicated.
    features_rewind_s: float = 900.0

    # Outcome attribution: a view, add-to-cart or purchase of an item counts for the
    # user's latest impression of it, as a click within the click window and, for a
    # purchase, as a conversion within the conversion window.
    outcome_click_window_s: float = 1_800.0
    outcome_conversion_window_s: float = 86_400.0
    # Impressions (and lists) the feature writer tracks at most, about 440 bytes each.
    outcome_max_tracked: int = 1_000_000

    # Per-request budget; past it, ranking is skipped for global popularity.
    request_timeout_ms: int = 50
    # Concurrent /v1/recommend requests before new ones get a 429.
    max_inflight: int = 256
    # Directory for request-log segments (recommend records only), shipped to object storage
    # for the promotion job; empty writes none.
    serve_log_dir: str = ""
    # A segment is finished after this many seconds or bytes.
    serve_log_segment_s: float = 300.0
    serve_log_segment_bytes: int = 64 * 1024 * 1024
    # Salt for hashing user ids in request logs.
    log_user_salt: str = "ranker"

    kafka_bootstrap: str = "localhost:19092"
    kafka_topic: str = "ranker.events.v2"
    kafka_group: str = "ranker-ingest"
    # Port of the ingestion process's metrics endpoint; 0 turns it off.
    ingest_metrics_port: int = 0
    offline_root: Path = Path("data/offline")
