"""Labeled impressions and time-based splits from a snapshot.

Labels (DESIGN.md §5.2)
    Each outcome (view, add_to_cart, transaction) is credited to the most
    recent impression of the same (user, item) at or before it, via an ASOF
    join, if it happened within ``window_hours``. An impression's label is the
    highest grade credited to it, 0 if none. Impressions younger than the
    window at snapshot time are *immature*: their outcomes may not have
    arrived yet, so they are dropped rather than mislabeled as negatives.

Splits (DESIGN.md §5.4)
    Time-based only: train < val < test by impression time. A deterministic,
    salted hash of ``user_id`` holds a fraction of users out of train and val
    entirely; they appear only in test, as the cold-start segment.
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
    """One served request: its context, the slate shown, and a label per slate item."""

    request_id: str
    user_id: str
    surface: str
    locale: str
    ts: datetime
    slate: list[str]  # impressed items in logged position order
    labels: list[int]  # graded label per slate item
    cold_user: bool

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

    def fit_events(self, cutoff: datetime) -> list[dict[str, Any]]:
        """Positive interactions strictly before ``cutoff``, cold users excluded.

        This is the only door through which models see history, so the
        point-in-time rule is enforced here and nowhere else.
        """
        rows = self.con.sql(
            f"""
            SELECT event_id, event_type, item_id, ts, surface, locale
            FROM ev
            WHERE event_type IN {OUTCOME_TYPES}
              AND ts < $cutoff
              AND user_id NOT IN (SELECT user_id FROM cold_users)
            ORDER BY ts, event_id
            """,
            params={"cutoff": cutoff},
        ).fetchall()
        return [
            {
                "event_id": r[0],
                "event_type": r[1],
                "item_id": r[2],
                "ts": r[3],
                "surface": r[4],
                "context": {"locale": r[5]} if r[5] else {},
            }
            for r in rows
        ]

    def requests(self, split: str) -> list[EvalRequest]:
        """All requests in ``split`` (``train``, ``val`` or ``test``), oldest first."""
        rows = self.con.sql(
            """
            SELECT request_id, user_id, surface, locale, min(ts) AS ts,
                   list(item_id ORDER BY position, item_id) AS slate,
                   list(label ORDER BY position, item_id) AS labels,
                   bool_or(cold_user) AS cold_user
            FROM labels
            WHERE split = $split
            GROUP BY request_id, user_id, surface, locale
            ORDER BY ts, request_id
            """,
            params={"split": split},
        ).fetchall()
        return [EvalRequest(*row) for row in rows]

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
               coalesce(locale, 'unknown') AS locale, ts
        FROM ev WHERE event_type = 'impression'
        """
    )
    # One candidate impression per (user, item, ts) so the ASOF match is
    # deterministic when a slate repeats at the same instant.
    con.execute(
        """
        CREATE TABLE imp_asof AS
        SELECT user_id, item_id, ts, min(impression_id) AS impression_id
        FROM imp GROUP BY user_id, item_id, ts
        """
    )
    con.execute(
        f"""
        CREATE TABLE credited AS
        SELECT i.impression_id, max(o.grade) AS grade, count(*) AS outcomes
        FROM (
            SELECT user_id, item_id, ts, CASE event_type {grade_case} END AS grade
            FROM ev WHERE event_type IN {tuple(sorted(grades))}
        ) o
        ASOF JOIN imp_asof i
          ON o.user_id = i.user_id AND o.item_id = i.item_id AND o.ts >= i.ts
        WHERE o.ts < i.ts + INTERVAL {window_s} SECOND
        GROUP BY i.impression_id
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
