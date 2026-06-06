"""Prometheus metrics.

Kept in one module so names and buckets stay consistent between the service,
dashboards, and alerts.
"""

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

# Ingestion (P1).
INGEST_EVENTS = Counter(
    "ranker_ingest_events_total",
    "Events seen by ingestion, by outcome (accepted, duplicate, or a rejection reason)",
    ["result"],
)

INGEST_BATCHES = Counter("ranker_ingest_batches_total", "Batches written and committed")

INGEST_LAG = Histogram(
    "ranker_ingest_lag_seconds",
    "Ingestion time minus event time (contract: p99 < 60 s for live traffic)",
    buckets=(0.5, 1, 5, 15, 30, 60, 300, 3600, 86_400, float("inf")),
)
