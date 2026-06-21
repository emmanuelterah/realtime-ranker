"""Configuration, loaded from environment with sane local defaults."""

from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Service settings, read from ``RANKER_*`` environment variables and ``.env``.

    Defaults suit local development; production overrides come from the k8s
    ConfigMap (``deploy/k8s/configmap.yaml``).
    """

    model_config = SettingsConfigDict(
        env_prefix="RANKER_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    service_name: str = "ranker"
    model_version: str = "popularity-0.1.0"
    log_level: str = "INFO"

    # Artifact produced by `make popularity`.
    popularity_path: Path = Path("artifacts/popularity.json")
    # In production, refuse to start without an artifact. Locally we prefer a
    # running-but-unready service so `/readyz` can explain what is missing.
    allow_missing_artifact: bool = True

    # Optional Redis-backed result cache. Empty string disables it.
    redis_url: str = ""
    cache_ttl_s: int = 300
    cache_max_entries: int = 10_000
    # Redis sits on the hot path, so its timeout is a slice of the 50 ms budget.
    redis_timeout_ms: int = 10
    breaker_failure_threshold: int = 5
    breaker_reset_s: float = 10.0

    # Request deadline guardrail (used by the load test and future stages).
    request_timeout_ms: int = 50

    # Ingestion (P1).
    kafka_bootstrap: str = "localhost:19092"
    kafka_topic: str = "ranker.events.v2"
    kafka_group: str = "ranker-ingest"
    offline_root: Path = Path("data/offline")
