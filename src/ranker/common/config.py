"""Service configuration."""

from __future__ import annotations

from pathlib import Path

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

    # Two-tower artifact root (with a LATEST pointer). Missing means popularity only.
    retrieval_dir: Path = Path("artifacts/retrieval")
    retrieval_candidates: int = 100
    retrieval_ef_search: int = 128
    retrieval_history_len: int = 20

    # Ranker artifact root (with a LATEST pointer). Missing means retrieval order.
    ranker_dir: Path = Path("artifacts/ranker")
    # Ranking is skipped when less than this much of the request budget remains.
    ranker_budget_ms: int = 15

    # Online feature store. Empty means features and history come from the artifacts.
    features_redis_url: str = ""
    features_prefix: str = "feat"
    features_timeout_ms: int = 5
    # Seconds between reads of every item aggregate from the store.
    features_refresh_s: float = 30.0

    # Per-request budget; past it, ranking is skipped for global popularity.
    request_timeout_ms: int = 50
    # Concurrent /v1/recommend requests before new ones get a 429.
    max_inflight: int = 256
    # Salt for hashing user ids in request logs.
    log_user_salt: str = "ranker"

    kafka_bootstrap: str = "localhost:19092"
    kafka_topic: str = "ranker.events.v2"
    kafka_group: str = "ranker-ingest"
    offline_root: Path = Path("data/offline")
