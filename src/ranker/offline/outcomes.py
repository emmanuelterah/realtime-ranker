"""Outcome report: click-through and conversion of served lists, per model version.

python -m ranker.offline.outcomes --serve-log logs/api.jsonl --out reports/outcomes.json

Impressions come from the event stream (the offline store by default); each is joined to
the API's request log by ``request_id`` for the version, bucket and list that were served.
Attribution follows ``ranker.ingestion.outcome_tracker``: an interaction tagged with the
``request_id`` of a list that showed the item counts for that impression; any other counts
for the user's latest impression of the item at or before it. It is a click within the
click window and, for a purchase, a conversion within the conversion window. Lists whose
window had not closed by the newest event are left out of that rate.

Intervals are 95% and account for one user contributing many lists: for a ratio
R = sum(y) / sum(x) over users u, the delta-method variance is

    var(R) = n / (n - 1) * sum((y_u - R * x_u) ** 2) / sum(x_u) ** 2
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

import duckdb
import numpy as np
import pyarrow as pa

from ranker.common.config import Settings
from ranker.offline.store import OfflineStore

Z95 = 1.959964
SERVE_LOG_SCHEMA = pa.schema(
    [
        pa.field("request_id", pa.string()),
        pa.field("served_version", pa.string()),
        pa.field("bucket", pa.string()),
        pa.field("fallback_reason", pa.string()),
        pa.field("served_items", pa.list_(pa.string())),
        pa.field("arms", pa.map_(pa.string(), pa.string())),
    ]
)


@dataclass(frozen=True)
class Windows:
    """Attribution windows in seconds."""

    click_s: float
    conversion_s: float


@dataclass(frozen=True)
class Rate:
    """A ratio over users with its standard error and 95% interval."""

    value: float | None
    low: float | None
    high: float | None
    numerator: int
    denominator: int
    se: float = 0.0

    @property
    def design_effect(self) -> float | None:
        """Variance over what independent rows would give, se**2 * n / (p * (1 - p))."""
        if self.value is None or self.low is None or not 0 < self.value < 1:
            return None
        return self.se**2 * self.denominator / (self.value * (1 - self.value))

    def to_json(self) -> dict[str, Any]:
        """JSON-ready dict, rounded to six places."""
        return {
            "value": _round(self.value),
            "low": _round(self.low),
            "high": _round(self.high),
            "numerator": self.numerator,
            "denominator": self.denominator,
            "design_effect": _round(self.design_effect),
        }


def ratio(numerators: np.ndarray, denominators: np.ndarray) -> Rate:
    """sum(numerators) / sum(denominators) with a delta-method interval clustered by row."""
    num = float(numerators.sum())
    den = float(denominators.sum())
    if den == 0:
        return Rate(None, None, None, int(num), 0)
    value = num / den
    n = len(denominators)
    if n < 2:
        return Rate(value, None, None, int(num), int(den))
    residual = numerators - value * denominators
    se = math.sqrt(n / (n - 1) * float((residual**2).sum())) / den
    low, high = max(0.0, value - Z95 * se), min(1.0, value + Z95 * se)
    return Rate(value, low, high, int(num), int(den), se)


def difference(after: Rate, before: Rate) -> dict[str, Any]:
    """after - before with a 95% interval that treats the two as independent."""
    if after.value is None or before.value is None:
        return {"value": None, "low": None, "high": None}
    diff = after.value - before.value
    se = math.hypot(after.se, before.se)
    return {
        "value": _round(diff),
        "low": _round(diff - Z95 * se),
        "high": _round(diff + Z95 * se),
    }


def _round(value: float | None) -> float | None:
    """``value`` rounded to six places."""
    return None if value is None else round(value, 6)


def _open_text(path: Path) -> TextIO:
    """``path`` opened for reading text, through gzip if it is named ``*.gz``."""
    if path.suffix == ".gz":
        return gzip.open(path, "rt", encoding="utf-8")
    return path.open(encoding="utf-8")


def recommend_records(paths: Iterable[Path]) -> Iterator[dict[str, Any]]:
    """``recommend`` records of the API's JSON logs, gzipped if named ``*.gz``, in file
    order; other lines are skipped."""
    for path in paths:
        with _open_text(path) as handle:
            for line in handle:
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(record, dict) and record.get("msg") == "recommend":
                    yield record


def _arms(record: dict[str, Any]) -> list[tuple[str, str]] | None:
    """The record's experiment arms, from ``arms`` or the older ``experiment`` and ``arm``."""
    arms = record.get("arms")
    if isinstance(arms, dict) and arms:
        return [(str(k), str(v)) for k, v in sorted(arms.items())]
    if record.get("experiment"):
        return [(str(record["experiment"]), str(record.get("arm")))]
    return None


def read_serve_log(paths: Sequence[Path]) -> pa.Table:
    """The request log's served lists as a table."""
    rows = [
        {
            "request_id": record.get("request_id"),
            "served_version": record.get("model_version"),
            "bucket": record.get("bucket"),
            "fallback_reason": record.get("fallback_reason"),
            "served_items": [str(item[0]) for item in record.get("items") or []],
            "arms": _arms(record),
        }
        for record in recommend_records(paths)
    ]
    return pa.Table.from_pylist(rows, schema=SERVE_LOG_SCHEMA)


def events_sql(path: str) -> str:
    """A DuckDB relation over events in Parquet (a file or glob) or JSONL."""
    columns = "event_id, event_type, user_id, item_id, ts, request_id, position, model_version"
    if path.endswith((".jsonl", ".json")):
        source = (
            f"read_json('{path}', format='newline_delimited', columns={{"
            "event_id: 'VARCHAR', event_type: 'VARCHAR', user_id: 'VARCHAR', "
            "item_id: 'VARCHAR', ts: 'TIMESTAMPTZ', request_id: 'VARCHAR', "
            "position: 'INTEGER', model_version: 'VARCHAR'})"
        )
    else:
        source = f"read_parquet('{path}', union_by_name = true)"
    return f"SELECT DISTINCT ON (event_id) {columns} FROM {source}"


def attribute(
    con: duckdb.DuckDBPyConnection, events: str, serve_log: pa.Table, windows: Windows
) -> None:
    """Create ``impressions`` (one row per impression, with outcomes) and ``lists``."""
    con.register("serve_log_arrow", serve_log)
    con.execute(f"CREATE OR REPLACE TEMP TABLE ev AS {events_sql(events)}")
    con.execute(
        """
        CREATE OR REPLACE TEMP TABLE served AS
        SELECT DISTINCT ON (request_id) * FROM serve_log_arrow WHERE request_id IS NOT NULL
        """
    )
    con.execute(
        """
        CREATE OR REPLACE TEMP TABLE imp AS
        SELECT event_id, user_id, item_id, ts, request_id, position, model_version
        FROM ev WHERE event_type = 'impression'
        """
    )
    con.execute(
        """
        CREATE OR REPLACE TEMP TABLE outc AS
        SELECT event_id, event_type, user_id, item_id, ts, nullif(request_id, '') AS request_id
        FROM ev WHERE event_type IN ('view', 'add_to_cart', 'transaction')
        """
    )
    con.execute(
        """
        CREATE OR REPLACE TEMP TABLE by_list AS
        SELECT DISTINCT ON (o.event_id) o.event_id AS out_id, i.event_id AS imp_id,
               o.event_type, epoch(o.ts) - epoch(i.ts) AS delay_s
        FROM outc o
        JOIN imp i
          ON o.request_id = i.request_id AND o.user_id = i.user_id
         AND o.item_id = i.item_id AND o.ts >= i.ts
        ORDER BY o.event_id, i.ts DESC
        """
    )
    con.execute(
        """
        CREATE OR REPLACE TEMP TABLE credit AS
        SELECT imp_id, event_type, delay_s, 'list' AS method FROM by_list
        UNION ALL
        SELECT i.event_id AS imp_id, o.event_type, epoch(o.ts) - epoch(i.ts) AS delay_s,
               CASE WHEN o.request_id IS NULL THEN 'last_touch' ELSE 'fallback' END AS method
        FROM (SELECT * FROM outc WHERE event_id NOT IN (SELECT out_id FROM by_list)) o
        ASOF JOIN imp i
          ON o.user_id = i.user_id AND o.item_id = i.item_id AND o.ts >= i.ts
        """
    )
    con.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE impressions AS
        SELECT i.*,
               s.request_id IS NOT NULL AS matched,
               coalesce(s.served_version, i.model_version, 'unknown') AS version,
               s.bucket, s.arms,
               s.served_version IS NOT NULL AND i.model_version IS NOT NULL
                   AND s.served_version <> i.model_version AS version_mismatch,
               s.request_id IS NOT NULL
                   AND coalesce(list_extract(s.served_items, i.position), '') <> i.item_id
                   AS item_mismatch,
               coalesce(bool_or(c.delay_s <= {windows.click_s}), false) AS clicked,
               coalesce(bool_or(c.event_type = 'transaction'
                                AND c.delay_s <= {windows.conversion_s}), false) AS converted
        FROM imp i
        LEFT JOIN credit c ON c.imp_id = i.event_id
        LEFT JOIN served s ON s.request_id = i.request_id
        GROUP BY ALL
        """
    )
    con.execute(
        """
        CREATE OR REPLACE TEMP TABLE lists AS
        SELECT request_id, any_value(version) AS version, any_value(bucket) AS bucket,
               any_value(arms) AS arms,
               min(user_id) AS user_id, min(ts) AS ts,
               bool_or(clicked) AS clicked, bool_or(converted) AS converted
        FROM impressions GROUP BY request_id
        """
    )


def _per_user(
    con: duckdb.DuckDBPyConnection, table: str, flag: str, where: str
) -> tuple[np.ndarray, np.ndarray]:
    """Per-user counts of rows with ``flag`` and of all rows in ``table`` matching ``where``."""
    rows = con.execute(
        f"SELECT sum({flag}::INT), count(*) FROM {table} WHERE {where} GROUP BY user_id"
    ).fetchall()
    if not rows:
        return np.zeros(0), np.zeros(0)
    data = np.asarray(rows, dtype=np.float64)
    return data[:, 0], data[:, 1]


def rate_where(con: duckdb.DuckDBPyConnection, table: str, flag: str, where: str) -> Rate:
    """The clustered rate of ``flag`` among rows of ``table`` matching ``where``."""
    return ratio(*_per_user(con, table, flag, where))


def newest_event(con: duckdb.DuckDBPyConnection) -> float:
    """Epoch seconds of the newest attributed event; 0 if there are none."""
    newest = con.execute("SELECT epoch(max(ts)) FROM ev").fetchone()
    return float(newest[0]) if newest and newest[0] is not None else 0.0


def closed(watermark: float, windows: Windows) -> tuple[str, str]:
    """SQL conditions for rows whose click and conversion windows closed by ``watermark``."""
    return (
        f"epoch(ts) <= {watermark - windows.click_s}",
        f"epoch(ts) <= {watermark - windows.conversion_s}",
    )


def report(
    events: str, serve_log: pa.Table, windows: Windows, con: duckdb.DuckDBPyConnection | None = None
) -> dict[str, Any]:
    """The outcome report as a JSON-ready dict."""
    con = con or duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    attribute(con, events, serve_log, windows)
    watermark = newest_event(con)
    click_cut, conversion_cut = closed(watermark, windows)

    versions = []
    rates: dict[str, dict[str, Rate]] = {}
    for version, first, last in con.execute(
        "SELECT version, min(ts), max(ts) FROM lists GROUP BY version ORDER BY min(ts), version"
    ).fetchall():
        scope = f"version = '{sql_quote(version)}'"
        version_rates = {
            "list_click_rate": rate_where(con, "lists", "clicked", f"{scope} AND {click_cut}"),
            "list_conversion_rate": rate_where(
                con, "lists", "converted", f"{scope} AND {conversion_cut}"
            ),
            "impression_click_rate": rate_where(
                con, "impressions", "clicked", f"{scope} AND {click_cut}"
            ),
        }
        rates[version] = version_rates
        versions.append(
            {
                "model_version": version,
                "first_shown": first.isoformat(),
                "last_shown": last.isoformat(),
                **_counts(con, scope),
                **{name: rate.to_json() for name, rate in version_rates.items()},
                "by_bucket": _by_bucket(con, scope, click_cut),
                "by_position": _by_position(con, scope, click_cut),
            }
        )
    return {
        "windows": {"click_s": windows.click_s, "conversion_s": windows.conversion_s},
        "newest_event": datetime.fromtimestamp(watermark, UTC).isoformat() if watermark else None,
        "quality": _quality(con),
        "versions": versions,
        "changes": _changes([v["model_version"] for v in versions], rates),
    }


def sql_quote(value: str) -> str:
    """``value`` with single quotes doubled for a SQL literal."""
    return value.replace("'", "''")


def _counts(con: duckdb.DuckDBPyConnection, scope: str) -> dict[str, int]:
    """Users, lists and impressions of one version."""
    users, lists = con.execute(
        f"SELECT count(DISTINCT user_id), count(*) FROM lists WHERE {scope}"
    ).fetchone() or (0, 0)
    (impressions,) = con.execute(f"SELECT count(*) FROM impressions WHERE {scope}").fetchone() or (
        0,
    )
    return {"users": int(users), "lists": int(lists), "impressions": int(impressions)}


def _by_bucket(con: duckdb.DuckDBPyConnection, scope: str, click_cut: str) -> dict[str, Any]:
    """List click rate per serving bucket, for lists found in the request log."""
    buckets = con.execute(
        f"SELECT DISTINCT bucket FROM lists WHERE {scope} AND bucket IS NOT NULL ORDER BY 1"
    ).fetchall()
    return {
        bucket: rate_where(
            con, "lists", "clicked", f"{scope} AND bucket = '{sql_quote(bucket)}' AND {click_cut}"
        ).to_json()
        for (bucket,) in buckets
    }


def _by_position(
    con: duckdb.DuckDBPyConnection, scope: str, click_cut: str
) -> list[dict[str, Any]]:
    """Impressions and click rate at each position."""
    rows = con.execute(
        f"""
        SELECT position, count(*), avg(clicked::INT) FROM impressions
        WHERE {scope} AND {click_cut} GROUP BY position ORDER BY position
        """
    ).fetchall()
    return [
        {"position": int(p), "impressions": int(n), "click_rate": _round(float(r))}
        for p, n, r in rows
    ]


def _quality(con: duckdb.DuckDBPyConnection) -> dict[str, int]:
    """How well the impressions agree with the request log."""
    row = con.execute(
        """
        SELECT count(*), count(DISTINCT request_id),
               count(DISTINCT request_id) FILTER (WHERE NOT matched),
               count(*) FILTER (WHERE item_mismatch),
               count(*) FILTER (WHERE version_mismatch)
        FROM impressions
        """
    ).fetchone() or (0, 0, 0, 0, 0)
    credited = dict(con.execute("SELECT method, count(*) FROM credit GROUP BY method").fetchall())
    (interactions,) = con.execute("SELECT count(*) FROM outc").fetchone() or (0,)
    (served,) = con.execute("SELECT count(*) FROM served").fetchone() or (0,)
    (unshown,) = con.execute(
        "SELECT count(*) FROM served s ANTI JOIN lists l ON s.request_id = l.request_id"
    ).fetchone() or (0,)
    return {
        "impressions": int(row[0]),
        "lists": int(row[1]),
        "lists_not_in_request_log": int(row[2]),
        "impressions_not_in_served_list": int(row[3]),
        "impressions_with_other_version": int(row[4]),
        "request_log_lists": int(served),
        "request_log_lists_without_impressions": int(unshown),
        "interactions": int(interactions),
        "credited_by_list": int(credited.get("list", 0)),
        "credited_by_last_touch": int(credited.get("last_touch", 0)),
        "tagged_credited_by_last_touch": int(credited.get("fallback", 0)),
    }


def _changes(order: list[str], rates: dict[str, dict[str, Rate]]) -> list[dict[str, Any]]:
    """Each version against the one first shown before it."""
    changes = []
    for before, after in zip(order, order[1:], strict=False):
        changes.append(
            {
                "from": before,
                "to": after,
                **{
                    name: difference(rates[after][name], rates[before][name])
                    for name in ("list_click_rate", "list_conversion_rate")
                },
            }
        )
    return changes


def summary(result: dict[str, Any]) -> Iterable[str]:
    """Human-readable lines for a report."""
    quality = result["quality"]
    yield (
        f"{quality['lists']} lists, {quality['impressions']} impressions; "
        f"{quality['lists_not_in_request_log']} lists not in the request log, "
        f"{quality['impressions_not_in_served_list']} impressions not in their served list"
    )
    yield f"{'version':<28} {'lists':>8} {'list CTR':>22} {'conversion':>22}"
    for v in result["versions"]:
        yield (
            f"{v['model_version']:<28} {v['lists']:>8} "
            f"{_fmt(v['list_click_rate']):>22} {_fmt(v['list_conversion_rate']):>22}"
        )
    for change in result["changes"]:
        yield (
            f"{change['from']} -> {change['to']}: list CTR {_fmt(change['list_click_rate'])}, "
            f"conversion {_fmt(change['list_conversion_rate'])}"
        )


def _fmt(rate: dict[str, Any]) -> str:
    """``value [low, high]`` in percent, or ``n/a``."""
    if rate["value"] is None:
        return "n/a"
    if rate["low"] is None:
        return f"{100 * rate['value']:.2f}%"
    return f"{100 * rate['value']:.2f}% [{100 * rate['low']:.2f}, {100 * rate['high']:.2f}]"


def main(argv: list[str] | None = None) -> None:
    """CLI entry point: write the report as JSON and print a summary."""
    cfg = Settings()
    parser = argparse.ArgumentParser(prog="python -m ranker.offline.outcomes")
    parser.add_argument(
        "--events",
        default=OfflineStore(cfg.offline_root).glob,
        help="Parquet file or glob, or JSONL (default: the offline store)",
    )
    parser.add_argument("--serve-log", type=Path, nargs="*", default=[], help="API JSON logs")
    parser.add_argument("--click-window", type=float, default=cfg.outcome_click_window_s)
    parser.add_argument("--conversion-window", type=float, default=cfg.outcome_conversion_window_s)
    parser.add_argument("--out", type=Path, default=Path("reports/outcomes.json"))
    args = parser.parse_args(argv)
    result = report(
        args.events,
        read_serve_log(args.serve_log),
        Windows(args.click_window, args.conversion_window),
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    for line in summary(result):
        print(line)
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
