"""Build the Grafana dashboards in deploy/grafana/dashboards from code.

    python scripts/build_dashboards.py              # write the JSON files
    python scripts/build_dashboards.py --check      # fail if they are out of date
    python scripts/build_dashboards.py --rules F    # every query as a recording rule, for promtool

The JSON is generated so that layout, data source and thresholds stay consistent,
and so the tests can check every query against the metrics the service exports.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

OUT = Path(__file__).parents[1] / "deploy" / "grafana" / "dashboards"
DATASOURCE = {"type": "prometheus", "uid": "prometheus"}
RATE = "$__rate_interval"
DEGRADED = "ranker_error|retrieval_error|pipeline_error|deadline_exceeded|ranker_skipped"
WIDTH = 24
RECOMMEND = 'endpoint="/v1/recommend"'
# Values a query may use only inside Grafana, replaced for promtool.
GRAFANA_VARIABLES = {"$__rate_interval": "1m"}


@dataclass(frozen=True)
class Query:
    """One PromQL query and its legend."""

    expr: str
    legend: str = ""
    instant: bool = False


@dataclass
class Panel:
    """A panel before layout: kind, title, queries, unit, thresholds and size."""

    kind: str
    title: str
    description: str
    queries: list[Query]
    unit: str = "short"
    width: int = 12
    height: int = 8
    thresholds: list[tuple[float, str]] = field(default_factory=list)
    stack: bool = False
    bars: bool = False
    minimum: float | None = None
    maximum: float | None = None

    def to_json(self, panel_id: int, x: int, y: int) -> dict[str, Any]:
        """Grafana JSON for this panel at grid position (``x``, ``y``)."""
        steps: list[dict[str, Any]] = [{"color": "green", "value": None}]
        steps += [{"color": color, "value": value} for value, color in self.thresholds]
        defaults: dict[str, Any] = {
            "unit": self.unit,
            "thresholds": {"mode": "absolute", "steps": steps},
        }
        if self.minimum is not None:
            defaults["min"] = self.minimum
        if self.maximum is not None:
            defaults["max"] = self.maximum
        if self.kind == "timeseries":
            defaults["custom"] = {
                "drawStyle": "bars" if self.bars else "line",
                "fillOpacity": 60 if self.bars else 10,
                "lineWidth": 1,
                "stacking": {"mode": "normal" if self.stack else "none"},
                "thresholdsStyle": {"mode": "line" if self.thresholds else "off"},
            }
        if self.kind == "stat":
            defaults["color"] = {"mode": "thresholds"}
        targets = [
            {
                "datasource": DATASOURCE,
                "expr": q.expr,
                "legendFormat": q.legend,
                "instant": q.instant,
                "range": not q.instant,
                "refId": chr(ord("A") + i),
            }
            for i, q in enumerate(self.queries)
        ]
        panel: dict[str, Any] = {
            "id": panel_id,
            "type": self.kind,
            "title": self.title,
            "description": self.description,
            "datasource": DATASOURCE,
            "gridPos": {"x": x, "y": y, "w": self.width, "h": self.height},
            "fieldConfig": {"defaults": defaults, "overrides": []},
            "targets": targets,
        }
        if self.kind == "table":
            panel["transformations"] = [
                {"id": "labelsToFields", "options": {}},
                {"id": "organize", "options": {"excludeByName": {"Time": True, "Value": True}}},
            ]
        if self.kind == "bargauge":
            panel["options"] = {"orientation": "horizontal", "displayMode": "basic"}
        return panel


def timeseries(title: str, description: str, *queries: Query, **kw: Any) -> Panel:
    """A time-series panel."""
    return Panel("timeseries", title, description, list(queries), **kw)


def stat(title: str, description: str, expr: str, **kw: Any) -> Panel:
    """A single-value panel, 6 columns wide and 4 high unless told otherwise."""
    kw.setdefault("width", 6)
    kw.setdefault("height", 4)
    return Panel("stat", title, description, [Query(expr)], **kw)


def quantile(q: float, histogram: str, selector: str = "") -> str:
    """PromQL for the ``q`` quantile of ``histogram`` across instances."""
    return f"histogram_quantile({q}, sum by (le) (rate({histogram}_bucket{{{selector}}}[{RATE}])))"


def age(gauge: str, aggregate: str = "max", by: str = "") -> str:
    """PromQL for the age of a timestamp gauge, ignoring series still at 0."""
    group = f" by ({by})" if by else ""
    return f"time() - {aggregate}{group} ({gauge} > 0)"


def dashboard(uid: str, title: str, description: str, rows: list[list[Panel]]) -> dict[str, Any]:
    """A dashboard laying ``rows`` out left to right, top to bottom."""
    panels, y, panel_id = [], 0, 1
    for row in rows:
        x = 0
        if sum(p.width for p in row) > WIDTH:
            raise ValueError(f"row too wide in {uid}: {[p.title for p in row]}")
        for panel in row:
            panels.append(panel.to_json(panel_id, x, y))
            panel_id += 1
            x += panel.width
        y += max(p.height for p in row)
    return {
        "uid": uid,
        "title": title,
        "description": description,
        "tags": ["ranker"],
        "editable": False,
        "schemaVersion": 39,
        "version": 1,
        "refresh": "30s",
        "time": {"from": "now-6h", "to": "now"},
        "timezone": "utc",
        "panels": panels,
    }


def serving() -> dict[str, Any]:
    """Traffic, latency against the 50 ms budget, fallbacks, shedding, cache and breakers."""
    total = f"sum(rate(ranker_requests_total{{{RECOMMEND}}}[{RATE}]))"
    return dashboard(
        "ranker-serving",
        "Ranker: serving",
        "Is the service answering, fast enough, and from the models rather than fallbacks?",
        [
            [
                Panel(
                    "table",
                    "Firing alerts",
                    "Alerts from deploy/prometheus/alerts.yml that are firing now; "
                    "docs/monitoring.md explains each one.",
                    [Query('ALERTS{alertstate="firing"}', instant=True)],
                    width=WIDTH,
                    height=5,
                )
            ],
            [
                stat("Recommend requests per second", "All replicas.", total, unit="reqps"),
                stat(
                    "Server errors",
                    "Share of recommend responses with a 5xx status.",
                    f'(sum(rate(ranker_requests_total{{{RECOMMEND},status=~"5.."}}[{RATE}]))'
                    f" or vector(0)) / {total}",
                    unit="percentunit",
                    thresholds=[(0.01, "red")],
                ),
                stat(
                    "p99 latency",
                    "End-to-end recommend latency; the budget is 50 ms.",
                    quantile(0.99, "ranker_request_latency_seconds", RECOMMEND),
                    unit="s",
                    thresholds=[(0.04, "orange"), (0.05, "red")],
                ),
                stat(
                    "Fallback share",
                    "Share of responses from a fallback path; HighFallbackRate fires above 10%.",
                    f"(sum(rate(ranker_fallback_total[{RATE}])) or vector(0)) / {total}",
                    unit="percentunit",
                    thresholds=[(0.05, "orange"), (0.1, "red")],
                ),
            ],
            [
                timeseries(
                    "Recommend latency",
                    "Quantiles across replicas. The red line is the 50 ms budget.",
                    Query(quantile(0.5, "ranker_request_latency_seconds", RECOMMEND), "p50"),
                    Query(quantile(0.95, "ranker_request_latency_seconds", RECOMMEND), "p95"),
                    Query(quantile(0.99, "ranker_request_latency_seconds", RECOMMEND), "p99"),
                    unit="s",
                    thresholds=[(0.05, "red")],
                ),
                timeseries(
                    "Requests by status",
                    "Recommend requests per second by HTTP status. 503 is load shedding.",
                    Query(
                        f"sum by (status) (rate(ranker_requests_total{{{RECOMMEND}}}[{RATE}]))",
                        "{{status}}",
                    ),
                    unit="reqps",
                    stack=True,
                ),
            ],
            [
                timeseries(
                    "Fallbacks by reason",
                    "no_history and cold users are expected; ranker_error, retrieval_error and "
                    "pipeline_error never are.",
                    Query(f"sum by (reason) (rate(ranker_fallback_total[{RATE}]))", "{{reason}}"),
                    unit="reqps",
                    stack=True,
                ),
                timeseries(
                    "Load shed",
                    "Requests refused with 503 because the in-flight limit was reached.",
                    Query(f"sum(rate(ranker_shed_total[{RATE}]))", "shed"),
                    unit="reqps",
                ),
            ],
            [
                timeseries(
                    "Result cache",
                    "Hit ratio of the result cache, and cache errors per second.",
                    Query(
                        f'sum(rate(ranker_cache_events_total{{result="hit"}}[{RATE}]))'
                        f" / sum(rate(ranker_cache_events_total[{RATE}]))",
                        "hit ratio",
                    ),
                    Query(
                        f"sum by (op) (rate(ranker_cache_errors_total[{RATE}]))", "errors {{op}}"
                    ),
                    minimum=0,
                ),
                timeseries(
                    "Circuit breakers",
                    "0 closed, 1 half-open, 2 open; the worst replica. BreakerOpen fires after "
                    "5 minutes open.",
                    Query("max by (breaker) (ranker_cache_breaker_state)", "{{breaker}}"),
                    minimum=0,
                    maximum=2,
                    thresholds=[(2, "red")],
                ),
            ],
            [
                timeseries(
                    "Event-loop lag",
                    "How late the loop wakes from a 50 ms sleep: the wait a new request has. "
                    "Probation rolls back above 100 ms and twice the baseline.",
                    Query(quantile(0.99, "ranker_event_loop_lag_seconds"), "p99"),
                    Query(quantile(0.5, "ranker_event_loop_lag_seconds"), "p50"),
                    unit="s",
                    thresholds=[(0.1, "red")],
                ),
                timeseries(
                    "Handler and end-to-end p99",
                    "The handler's own time against the whole request; a gap is middleware, "
                    "serialisation and queueing.",
                    Query(quantile(0.99, "ranker_recommend_latency_seconds"), "handler"),
                    Query(
                        quantile(0.99, "ranker_request_latency_seconds", RECOMMEND), "end to end"
                    ),
                    unit="s",
                ),
            ],
        ],
    )


def features_and_drift() -> dict[str, Any]:
    """Freshness of features and artifacts, feature reads, PSI against training, and
    ingestion."""
    heartbeat = age("ranker_feature_writer_heartbeat_timestamp_seconds")
    newest = age("ranker_feature_newest_event_timestamp_seconds")
    refresh = age("ranker_feature_refresh_timestamp_seconds", "min")
    return dashboard(
        "ranker-features-drift",
        "Ranker: features and drift",
        "Is the data behind the models fresh, do live inputs look like training, and is "
        "ingestion keeping up?",
        [
            [
                stat(
                    "Writer heartbeat age",
                    "FeatureWriterDown pages above 2 minutes.",
                    heartbeat,
                    unit="s",
                    thresholds=[(60, "orange"), (120, "red")],
                ),
                stat(
                    "Newest event age",
                    "Time since the newest event reached the store. FeatureEventsStale warns "
                    "above 1 hour.",
                    newest,
                    unit="s",
                    thresholds=[(900, "orange"), (3600, "red")],
                ),
                stat(
                    "Oldest item refresh",
                    "The replica with the oldest item aggregates. ItemFeaturesNotRefreshed "
                    "pages above 5 minutes.",
                    refresh,
                    unit="s",
                    thresholds=[(120, "orange"), (300, "red")],
                ),
                stat(
                    "Oldest artifact data",
                    "Age of the newest event behind the oldest loaded artifact. ArtifactDataOld "
                    "warns above 7 days.",
                    "max(" + age("ranker_artifact_data_timestamp_seconds", by="artifact") + ")",
                    unit="s",
                    thresholds=[(5 * 86400, "orange"), (7 * 86400, "red")],
                ),
            ],
            [
                timeseries(
                    "Feature freshness",
                    "Ages of the writer heartbeat, the newest event and the oldest item refresh.",
                    Query(heartbeat, "writer heartbeat"),
                    Query(newest, "newest event"),
                    Query(refresh, "item refresh"),
                    unit="s",
                ),
                timeseries(
                    "Artifact data age",
                    "Age of the newest event each loaded artifact was built from.",
                    Query(
                        age("ranker_artifact_data_timestamp_seconds", by="artifact"),
                        "{{artifact}}",
                    ),
                    unit="s",
                    thresholds=[(7 * 86400, "red")],
                ),
            ],
            [
                timeseries(
                    "User feature source",
                    "Where each request's user features came from: the online store or the "
                    "artifact.",
                    Query(
                        f"sum by (source) (rate(ranker_feature_source_total[{RATE}]))",
                        "{{source}}",
                    ),
                    unit="reqps",
                    stack=True,
                ),
                timeseries(
                    "Feature store errors",
                    "Failed online-store reads by operation and reason.",
                    Query(
                        f"sum by (op, reason) (rate(ranker_feature_errors_total[{RATE}]))",
                        "{{op}} {{reason}}",
                    ),
                    unit="reqps",
                ),
            ],
            [
                timeseries(
                    "Feature store memory",
                    "Memory the feature store's Redis uses and its maxmemory, read by the writer "
                    "at each heartbeat. Writes are refused at the limit; FeatureStoreMemoryHigh "
                    "warns above 85%.",
                    Query("max(ranker_feature_store_memory_bytes)", "used"),
                    Query("max(ranker_feature_store_maxmemory_bytes > 0)", "limit"),
                    unit="bytes",
                    minimum=0,
                ),
            ],
            [
                timeseries(
                    "Stable-feature PSI",
                    "PSI of each stable feature over the last closed daily window. "
                    "RankerFeatureDrift fires above 0.6.",
                    Query('max by (feature) (ranker_feature_psi{kind="stable"})', "{{feature}}"),
                    minimum=0,
                    thresholds=[(0.6, "red")],
                ),
                timeseries(
                    "Score PSI",
                    "RankerScoreDrift fires above 0.05.",
                    Query("max(ranker_score_psi)", "score"),
                    width=6,
                    minimum=0,
                    thresholds=[(0.05, "red")],
                ),
                timeseries(
                    "Trending-feature PSI",
                    "Features that drift by construction; shown, never alerted on.",
                    Query('max by (feature) (ranker_feature_psi{kind="trending"})', "{{feature}}"),
                    width=6,
                    minimum=0,
                ),
            ],
            [
                Panel(
                    "bargauge",
                    "Latest PSI by stable feature",
                    "The last closed window, highest first.",
                    [
                        Query(
                            'sort_desc(max by (feature) (ranker_feature_psi{kind="stable"}))',
                            "{{feature}}",
                            instant=True,
                        )
                    ],
                    height=10,
                    minimum=0,
                    maximum=1,
                    thresholds=[(0.3, "orange"), (0.6, "red")],
                ),
                stat(
                    "Drift windows closed, last 24 hours",
                    "One per replica per day when traffic is steady; none means no window has "
                    "enough ranked requests.",
                    "sum(increase(ranker_drift_windows_total[24h])) or vector(0)",
                    width=12,
                ),
            ],
            [
                timeseries(
                    "Ingested events by result",
                    "accepted, duplicate, or a rejection reason. IngestionRejecting warns "
                    "when rejections pass 1% for 15 minutes.",
                    Query(
                        f"sum by (result) (rate(ranker_ingest_events_total[{RATE}]))",
                        "{{result}}",
                    ),
                    width=6,
                    unit="reqps",
                    stack=True,
                ),
                timeseries(
                    "Ingestion event lag p99",
                    "Ingestion time minus event time. IngestionLagging warns above 60 s.",
                    Query(quantile(0.99, "ranker_ingest_lag_seconds"), "p99"),
                    width=6,
                    unit="s",
                    thresholds=[(60, "red")],
                ),
                timeseries(
                    "Ingestion flush p99",
                    "Writing a batch to the offline store, flushing dead letters and committing.",
                    Query(quantile(0.99, "ranker_ingest_flush_seconds"), "p99"),
                    width=6,
                    unit="s",
                ),
                stat(
                    "Since ingestion last polled",
                    "IngestionDown warns above 2 minutes.",
                    age("ranker_ingest_heartbeat_timestamp_seconds"),
                    width=6,
                    height=8,
                    unit="s",
                    thresholds=[(120, "red")],
                ),
            ],
        ],
    )


def releases() -> dict[str, Any]:
    """Serving versions, reloads, shadow trials, probation and artifact sync."""
    refused = 'result=~"rejected|failed|rolled_back"'
    return dashboard(
        "ranker-releases",
        "Ranker: releases",
        "What is serving, how it got there, what was refused or rolled back, and how "
        "users responded to each version.",
        [
            [
                Panel(
                    "table",
                    "Serving versions",
                    "Each component's version on each replica.",
                    [
                        Query(
                            "max by (instance, component, version) (ranker_model_info)",
                            instant=True,
                        )
                    ],
                    height=6,
                ),
                stat(
                    "Since models were loaded",
                    "On the replica that loaded most recently.",
                    age("ranker_model_loaded_timestamp_seconds"),
                    unit="s",
                    height=6,
                ),
                stat(
                    "Refused or rolled back, last 24 hours",
                    "Publishes rejected, failed or rolled back on probation.",
                    f"sum(increase(ranker_model_reloads_total{{{refused}}}[24h])) or vector(0)",
                    height=6,
                    thresholds=[(1, "orange")],
                ),
            ],
            [
                timeseries(
                    "Reload outcomes",
                    "swapped, kept and unchanged are normal; rejected, failed and rolled_back "
                    "raise ModelReloadRefused or ModelRolledBack.",
                    Query(
                        f"sum by (result) (increase(ranker_model_reloads_total[{RATE}]))",
                        "{{result}}",
                    ),
                    bars=True,
                    stack=True,
                ),
                timeseries(
                    "Reload load-and-check time",
                    "Time the last candidate took to build and smoke-test, per replica.",
                    Query("ranker_model_reload_duration_seconds", "{{instance}}"),
                    unit="s",
                ),
            ],
            [
                timeseries(
                    "Shadow overlap",
                    "Mean share of served top-k items the running candidate also ranks. "
                    "A trial fails below its bound (0.5 by default).",
                    Query("ranker_shadow_overlap", "{{instance}}"),
                    width=8,
                    minimum=0,
                    maximum=1,
                    unit="percentunit",
                ),
                timeseries(
                    "Shadow requests",
                    "Requests ranked again by a shadow candidate after their response.",
                    Query(f"sum(rate(ranker_shadow_requests_total[{RATE}]))", "shadow"),
                    width=8,
                    unit="reqps",
                ),
                timeseries(
                    "Event-loop lag p99",
                    "The probation signal for an overloaded worker; it rolls back above "
                    "100 ms and twice the baseline.",
                    Query(quantile(0.99, "ranker_event_loop_lag_seconds"), "p99"),
                    width=8,
                    unit="s",
                    thresholds=[(0.1, "red")],
                ),
            ],
            [
                timeseries(
                    "Artifact pulls",
                    "Pulls from object storage by kind and result; updated means a new "
                    "version arrived.",
                    Query(
                        f"sum by (kind, result) (increase(ranker_sync_pulls_total[{RATE}]))",
                        "{{kind}} {{result}}",
                    ),
                    width=8,
                    bars=True,
                ),
                timeseries(
                    "Pulled bytes",
                    "Bytes downloaded, and bytes copied from a local version with the same hash.",
                    Query(
                        f"sum by (source) (increase(ranker_sync_bytes_total[{RATE}]))",
                        "{{source}}",
                    ),
                    width=8,
                    unit="decbytes",
                    bars=True,
                    stack=True,
                ),
                timeseries(
                    "Since last successful pull",
                    "ArtifactSyncFailing warns above 10 minutes.",
                    Query(age("ranker_sync_success_timestamp_seconds", by="kind"), "{{kind}}"),
                    width=8,
                    unit="s",
                    thresholds=[(600, "red")],
                ),
            ],
            [
                Panel(
                    "table",
                    "Running experiments",
                    "Each experiment's pinned versions and parameters and its share of users; "
                    "empty without experiments.",
                    [
                        Query(
                            "max by (experiment, component, version) (ranker_canary_info)",
                            instant=True,
                        )
                    ],
                    width=6,
                ),
                timeseries(
                    "Experiment requests by arm",
                    "Recommend requests in each experiment's arms.",
                    Query(
                        f"sum by (experiment, arm) (rate(ranker_canary_requests_total[{RATE}]))",
                        "{{experiment}} {{arm}}",
                    ),
                    width=6,
                    unit="reqps",
                ),
                timeseries(
                    "Experiment degraded share by arm",
                    "Errors, deadline misses and skipped ranking per arm. CanaryDegraded warns "
                    "when a candidate arm is 5 points above its control.",
                    Query(
                        "(sum by (experiment, arm) (rate(ranker_canary_requests_total"
                        f'{{reason=~"{DEGRADED}"}}[{RATE}])) or 0 * sum by (experiment, arm) '
                        f"(rate(ranker_canary_requests_total[{RATE}]))) / sum by (experiment, arm) "
                        f"(rate(ranker_canary_requests_total[{RATE}]))",
                        "{{experiment}} {{arm}}",
                    ),
                    width=6,
                    minimum=0,
                    unit="percentunit",
                ),
                timeseries(
                    "Experiment pipeline p99 by arm",
                    "Time inside the ranking pipeline per arm.",
                    Query(
                        "histogram_quantile(0.99, sum by (le, experiment, arm) "
                        f"(rate(ranker_canary_latency_seconds_bucket[{RATE}])))",
                        "{{experiment}} {{arm}}",
                    ),
                    width=6,
                    unit="s",
                ),
            ],
            [
                timeseries(
                    "List click rate by version, 1 hour",
                    "Share of shown lists with an item viewed, carted or bought within the "
                    "click window, from the feature writer. Lists in their open window are "
                    "not clicked yet, so a falling rate needs make outcomes to confirm.",
                    Query(_outcome_rate("clicked", "1h"), "{{model_version}}"),
                    width=6,
                    minimum=0,
                    unit="percentunit",
                ),
                timeseries(
                    "List conversion by version, 6 hours",
                    "Share of shown lists with an item bought within the conversion window.",
                    Query(_outcome_rate("converted", "6h"), "{{model_version}}"),
                    width=6,
                    minimum=0,
                    unit="percentunit",
                ),
                timeseries(
                    "Lists shown by version",
                    "Lists with impressions on the event stream. ImpressionsMissing warns "
                    "when the API serves but none arrive.",
                    Query(
                        "sum by (model_version) (rate(ranker_outcomes_total"
                        f'{{unit="list",outcome="shown"}}[{RATE}]))',
                        "{{model_version}}",
                    ),
                    width=6,
                    unit="reqps",
                ),
                timeseries(
                    "Feature writer events",
                    "Stream events applied, already seen, or rejected by validation.",
                    Query(
                        f"sum by (result) (rate(ranker_feature_writer_events_total[{RATE}]))",
                        "{{result}}",
                    ),
                    width=6,
                    unit="reqps",
                    stack=True,
                ),
            ],
            [
                timeseries(
                    "Feature writer retries and replays",
                    "Store calls retried after connection or cluster errors, and replays of the "
                    "recent stream after a store primary was replaced, in the last 15 minutes.",
                    Query("sum(increase(ranker_feature_writer_retries_total[15m]))", "retries"),
                    Query("sum(increase(ranker_feature_writer_rewinds_total[15m]))", "replays"),
                    width=6,
                ),
            ],
        ],
    )


def _outcome_rate(outcome: str, window: str) -> str:
    """Share of shown lists with ``outcome`` over ``window``, per model version."""
    per_version = "sum by (model_version) (rate(ranker_outcomes_total{{{}}}[{}]))"
    return (
        per_version.format(f'unit="list",outcome="{outcome}"', window)
        + " / "
        + per_version.format('unit="list",outcome="shown"', window)
    )


DASHBOARDS = {
    "ranker-serving.json": serving,
    "ranker-features-drift.json": features_and_drift,
    "ranker-releases.json": releases,
}


def render() -> dict[str, str]:
    """File name -> JSON text of every dashboard."""
    return {name: json.dumps(build(), indent=2) + "\n" for name, build in DASHBOARDS.items()}


def all_queries(boards: dict[str, str]) -> dict[str, list[str]]:
    """Dashboard uid -> every query expression in it."""
    out = {}
    for text in boards.values():
        board = json.loads(text)
        out[board["uid"]] = [t["expr"] for p in board["panels"] for t in p["targets"]]
    return out


def as_rules(boards: dict[str, str]) -> str:
    """Every query as a recording rule with Grafana variables filled in, for promtool."""
    groups = []
    for uid, exprs in all_queries(boards).items():
        rules = []
        for i, expr in enumerate(exprs):
            for variable, value in GRAFANA_VARIABLES.items():
                expr = expr.replace(variable, value)
            rules.append({"record": f"dashboard:{re.sub(r'\W', '_', uid)}:{i}", "expr": expr})
        groups.append({"name": uid, "rules": rules})
    return yaml.safe_dump({"groups": groups}, sort_keys=False)


def main(argv: list[str] | None = None) -> None:
    """CLI: write, check or export the dashboards."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="fail if the files are stale")
    parser.add_argument("--rules", type=Path, default=None, help="write queries as rules here")
    args = parser.parse_args(argv)
    boards = render()
    if args.rules is not None:
        args.rules.parent.mkdir(parents=True, exist_ok=True)
        args.rules.write_text(as_rules(boards), encoding="utf-8")
        return
    if args.check:
        stale = [n for n, text in boards.items() if (OUT / n).read_text(encoding="utf-8") != text]
        if stale:
            sys.exit(f"stale dashboards, run scripts/build_dashboards.py: {', '.join(stale)}")
        return
    OUT.mkdir(parents=True, exist_ok=True)
    for name, text in boards.items():
        (OUT / name).write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
