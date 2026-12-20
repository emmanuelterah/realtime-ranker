"""Labeled impressions and time-based splits from a snapshot.

An outcome labels the latest earlier impression of the same (user, item)
within ``window_hours``. Impressions younger than the window are dropped.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb

from ranker.training.config import EvalConfig

OUTCOME_TYPES = ("view", "add_to_cart", "transaction")


def is_cold_user(user_id: str, salt: str, fraction: float) -> bool:
    """Deterministically put ``user_id`` in the cold-start holdout with chance ``fraction``."""
    if fraction <= 0:
        return False
    digest = hashlib.sha1(f"{salt}:{user_id}".encode()).digest()
    return int.from_bytes(digest[:8], "big") / 2**64 < fraction


@dataclass(frozen=True)
class SplitBoundaries:
    """The instants that separate train, val and test."""

    start: datetime
    val_start: datetime
    test_start: datetime
    end: datetime

    def to_dict(self) -> dict[str, str]:
        """ISO 8601 strings, for reports."""
        return {k: v.isoformat() for k, v in self.__dict__.items()}


@dataclass
class EvalRequest:
    """A served request: context, slate, and a label per slate item."""

    request_id: str
    user_id: str
    surface: str
    locale: str
    device: str
    ts: datetime
    slate: list[str]
    labels: list[int]
    cold_user: bool
    history: list[str] = field(default_factory=list)

    @property
    def gains(self) -> dict[str, int]:
        """Positive items in the slate and their best grade."""
        out: dict[str, int] = {}
        for item, label in zip(self.slate, self.labels, strict=True):
            if label > 0:
                out[item] = max(label, out.get(item, 0))
        return out


@dataclass
class Dataset:
    """A labeled, split view over one snapshot, backed by an in-memory DuckDB."""

    con: duckdb.DuckDBPyConnection
    snapshot_id: str
    boundaries: SplitBoundaries
    cold_users: frozenset[str]
    stats: dict[str, Any] = field(default_factory=dict)
    _replay: list[dict[str, Any]] | None = field(default=None, repr=False)

    def fit_events(
        self, cutoff: datetime, *, include_cold: bool = False, impressions: bool = False
    ) -> list[dict[str, Any]]:
        """Positive interactions (and impressions if asked) before ``cutoff``, oldest first;
        cold-start users excluded unless asked."""
        rows = self.con.sql(
            f"""
            SELECT event_id, event_type, user_id, item_id, ts, surface, locale, device
            FROM ev
            WHERE (event_type IN {OUTCOME_TYPES} OR ($impressions AND event_type = 'impression'))
              AND ts < $cutoff
              AND ($include_cold OR user_id NOT IN (SELECT user_id FROM cold_users))
            ORDER BY ts, event_id
            """,
            params={"cutoff": cutoff, "include_cold": include_cold, "impressions": impressions},
        ).fetchall()
        return [
            {
                "event_id": r[0],
                "event_type": r[1],
                "user_id": r[2],
                "item_id": r[3],
                "ts": r[4],
                "surface": r[5],
                "context": {k: v for k, v in (("locale", r[6]), ("device", r[7])) if v is not None},
            }
            for r in rows
        ]

    def replay_stream(self) -> list[dict[str, Any]]:
        """Every positive event and impression, cold-start users included, oldest first.

        Built once and shared: callers must not modify the list or its events.
        """
        if self._replay is None:
            after_last = self.last_event() + timedelta(microseconds=1)
            self._replay = self.fit_events(after_last, include_cold=True, impressions=True)
        return self._replay

    def replay_before(self, cutoff: datetime) -> list[dict[str, Any]]:
        """``fit_events(cutoff, impressions=True)``, as references into the shared stream."""
        stream = self.replay_stream()
        cold = self.cold_users
        return [e for e in stream if e["ts"] < cutoff and e["user_id"] not in cold]

    def requests(self, split: str, history_len: int = 20) -> list[EvalRequest]:
        """Requests in ``split``, oldest first, each with up to ``history_len`` prior items.

        ``history`` holds the user's positive interactions strictly before the
        request, most recent first.
        """
        return self._requests("split = $split", {"split": split}, history_len)

    def requests_between(
        self, start: datetime, end: datetime, history_len: int = 20
    ) -> list[EvalRequest]:
        """Non-holdout requests with ``start <= ts < end``, oldest first, with history."""
        return self._requests(
            "ts >= $start AND ts < $end AND NOT cold_user",
            {"start": start, "end": end},
            history_len,
        )

    def impressions_before(
        self, cutoff: datetime, *, include_cold: bool = False
    ) -> list[tuple[str, datetime]]:
        """(item_id, ts) of impressions before ``cutoff``; holdout users excluded unless asked."""
        rows = self.con.sql(
            """
            SELECT item_id, ts FROM ev
            WHERE event_type = 'impression' AND ts < $cutoff
              AND ($include_cold OR user_id NOT IN (SELECT user_id FROM cold_users))
            ORDER BY ts, event_id
            """,
            params={"cutoff": cutoff, "include_cold": include_cold},
        ).fetchall()
        return [(r[0], r[1]) for r in rows]

    def _requests(self, where: str, params: dict[str, Any], history_len: int) -> list[EvalRequest]:
        """Requests from ``labels`` matching ``where``, with history."""
        rows = self.con.sql(
            f"""
            WITH req AS (
                SELECT request_id, user_id, surface, locale, any_value(device) AS device,
                       min(ts) AS ts,
                       list(item_id ORDER BY position, item_id) AS slate,
                       list(label ORDER BY position, item_id) AS labels,
                       bool_or(cold_user) AS cold_user
                FROM labels
                WHERE {where}
                GROUP BY request_id, user_id, surface, locale
            ),
            prior AS (
                SELECT r.request_id, p.item_id, p.ts, p.event_id,
                       row_number() OVER (
                           PARTITION BY r.request_id ORDER BY p.ts DESC, p.event_id DESC
                       ) AS n
                FROM req r
                JOIN ev p ON p.user_id = r.user_id AND p.ts < r.ts
                WHERE p.event_type IN {OUTCOME_TYPES}
            ),
            hist AS (
                SELECT request_id, list(item_id ORDER BY n) AS history
                FROM prior WHERE n <= $history_len GROUP BY request_id
            )
            SELECT req.*, coalesce(hist.history, []) AS history
            FROM req LEFT JOIN hist USING (request_id)
            ORDER BY ts, request_id
            """,
            params={**params, "history_len": history_len},
        ).fetchall()
        return [EvalRequest(*row) for row in rows]

    def last_event(self) -> datetime:
        """Timestamp of the snapshot's latest event."""
        return self.con.sql("SELECT max(ts) FROM ev").fetchall()[0][0]

    def catalog(self) -> list[str]:
        """Every item id in the snapshot, sorted."""
        return [r[0] for r in self.con.sql("SELECT DISTINCT item_id FROM ev ORDER BY 1").fetchall()]


def build_dataset(snapshot_dir: Path, cfg: EvalConfig) -> Dataset:
    """Label impressions, drop immature ones, and assign splits for one snapshot."""
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    con.execute(
        f"CREATE VIEW ev AS SELECT * FROM read_parquet('{snapshot_dir / 'events.parquet'}')"
    )

    grades = {k: int(v) for k, v in cfg.labels.grades.items() if k in OUTCOME_TYPES}
    grade_case = " ".join(f"WHEN '{k}' THEN {v}" for k, v in sorted(grades.items()))
    window_s = int(cfg.labels.window_hours * 3600)

    con.execute(
        """
        CREATE TABLE imp AS
        SELECT event_id AS impression_id, request_id, user_id, item_id, position,
               coalesce(surface, 'unknown') AS surface,
               coalesce(locale, 'unknown') AS locale,
               coalesce(device, 'unknown') AS device, ts
        FROM ev WHERE event_type = 'impression'
        """
    )
    # One impression per (user, item, ts) keeps the ASOF join deterministic.
    con.execute(
        """
        CREATE TABLE imp_asof AS
        SELECT user_id, item_id, ts, min(impression_id) AS impression_id
        FROM imp GROUP BY user_id, item_id, ts
        """
    )
    # An outcome tagged with the request_id of a list that showed the item counts for that
    # impression; any other for the user's latest earlier impression of the item.
    con.execute(
        f"""
        CREATE TABLE outc AS
        SELECT event_id, user_id, item_id, ts, nullif(request_id, '') AS request_id,
               CASE event_type {grade_case} END AS grade
        FROM ev WHERE event_type IN {tuple(sorted(grades))}
        """
    )
    con.execute(
        """
        CREATE TABLE by_list AS
        SELECT DISTINCT ON (o.event_id) o.event_id, i.impression_id, o.grade, o.ts,
               i.ts AS shown_at
        FROM outc o
        JOIN imp i
          ON o.request_id = i.request_id AND o.user_id = i.user_id
         AND o.item_id = i.item_id AND o.ts >= i.ts
        ORDER BY o.event_id, i.ts DESC, i.impression_id
        """
    )
    con.execute(
        f"""
        CREATE TABLE credited AS
        SELECT impression_id, max(grade) AS grade, count(*) AS outcomes
        FROM (
            SELECT impression_id, grade, ts, shown_at FROM by_list
            UNION ALL
            SELECT i.impression_id, o.grade, o.ts, i.ts AS shown_at
            FROM (SELECT * FROM outc WHERE event_id NOT IN (SELECT event_id FROM by_list)) o
            ASOF JOIN imp_asof i
              ON o.user_id = i.user_id AND o.item_id = i.item_id AND o.ts >= i.ts
        )
        WHERE ts < shown_at + INTERVAL {window_s} SECOND
        GROUP BY impression_id
        """
    )

    max_ts: datetime = con.sql("SELECT max(ts) FROM ev").fetchall()[0][0]
    maturity_cutoff = max_ts - timedelta(seconds=window_s)

    users = [r[0] for r in con.sql("SELECT DISTINCT user_id FROM imp ORDER BY 1").fetchall()]
    s = cfg.splits
    cold = frozenset(u for u in users if is_cold_user(u, s.cold_user_salt, s.cold_user_fraction))
    con.execute("CREATE TABLE cold_users(user_id VARCHAR)")
    if cold:
        con.executemany("INSERT INTO cold_users VALUES (?)", [(u,) for u in sorted(cold)])

    bounds = con.sql(
        "SELECT min(ts), max(ts) FROM imp WHERE ts <= $cut", params={"cut": maturity_cutoff}
    ).fetchall()[0]
    if bounds[0] is None:
        raise SystemExit("no mature impressions: the snapshot is shorter than the label window")
    start, end = bounds
    span = end - start
    boundaries = SplitBoundaries(
        start=start,
        val_start=start + span * (1 - s.val_fraction - s.test_fraction),
        test_start=start + span * (1 - s.test_fraction),
        end=end,
    )

    con.execute(
        """
        CREATE TABLE labels AS
        SELECT i.*, coalesce(c.grade, 0) AS label,
               (i.user_id IN (SELECT user_id FROM cold_users)) AS cold_user,
               CASE
                 WHEN i.ts >= $test_start THEN 'test'
                 WHEN i.user_id IN (SELECT user_id FROM cold_users) THEN 'excluded'
                 WHEN i.ts >= $val_start THEN 'val'
                 ELSE 'train'
               END AS split
        FROM imp i LEFT JOIN credited c USING (impression_id)
        WHERE i.ts <= $cut
        """,
        {
            "test_start": boundaries.test_start,
            "val_start": boundaries.val_start,
            "cut": maturity_cutoff,
        },
    )

    stats_rows = con.sql(
        """
        SELECT split, count(*) AS impressions, count(DISTINCT request_id) AS requests,
               avg(CASE WHEN label > 0 THEN 1.0 ELSE 0.0 END) AS positive_rate
        FROM labels GROUP BY split ORDER BY split
        """
    ).fetchall()
    total_imp = con.sql("SELECT count(*) FROM imp").fetchall()[0][0]
    mature_imp = con.sql("SELECT count(*) FROM labels").fetchall()[0][0]
    credited = con.sql("SELECT coalesce(sum(outcomes), 0) FROM credited").fetchall()[0][0]
    outcomes = con.sql(
        f"SELECT count(*) FROM ev WHERE event_type IN {tuple(sorted(grades))}"
    ).fetchall()[0][0]

    stats = {
        "impressions": int(total_imp),
        "mature_impressions": int(mature_imp),
        "label_maturity": round(mature_imp / total_imp, 6) if total_imp else 0.0,
        "outcomes": int(outcomes),
        "outcomes_credited_to_impression": int(credited),
        "attribution_rate": round(credited / outcomes, 6) if outcomes else 0.0,
        "users": len(users),
        "cold_users": len(cold),
        "splits": {
            r[0]: {
                "impressions": int(r[1]),
                "requests": int(r[2]),
                "positive_rate": round(float(r[3]), 6),
            }
            for r in stats_rows
        },
    }
    return Dataset(con, snapshot_dir.name, boundaries, cold, stats)
