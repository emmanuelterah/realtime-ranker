"""Data contracts over a snapshot (DESIGN.md §5.6). Contracts live in code and
run in CI, not in a wiki.

    python -m ranker.ingestion.contracts --root data/offline [--snapshot ID]

Exit code 1 if any blocking contract fails.

Event lag (p99 < 60 s) is a property of live traffic, not of a snapshot of
historical data, so it is measured by ``ranker_ingest_lag_seconds`` at
ingestion time instead of here.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path

import duckdb

from ranker.offline.snapshot import load_manifest, resolve_snapshot


@dataclass(frozen=True)
class ContractResult:
    """Outcome of one contract: measured value, threshold, and whether it blocks."""

    name: str
    value: float
    threshold: str
    passed: bool
    blocking: bool = True


def check(snapshot_dir: Path, catalog: set[str] | None = None) -> list[ContractResult]:
    """Run every data contract against one snapshot.

    ``catalog`` enables the catalog-completeness check. Results come back in a
    fixed order; blocking failures should fail CI, warnings only report.
    """
    manifest = load_manifest(snapshot_dir)
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    con.execute(
        f"CREATE VIEW ev AS SELECT * FROM read_parquet('{snapshot_dir / 'events.parquet'}')"
    )

    def scalar(sql: str) -> float:
        """Run a single-value SQL query and return it as a float (0.0 for NULL)."""
        value = con.sql(sql).fetchall()[0][0]
        return float(value or 0.0)

    results: list[ContractResult] = []

    null_rate = scalar(
        "SELECT avg(CASE WHEN request_id IS NULL OR request_id = '' THEN 1 ELSE 0 END) "
        "FROM ev WHERE event_type = 'impression'"
    )
    results.append(
        ContractResult("impression_request_id_null_rate", null_rate, "== 0", null_rate == 0)
    )

    total = manifest.rows + manifest.duplicates_dropped
    dup_rate = manifest.duplicates_dropped / total if total else 0.0
    results.append(ContractResult("duplicate_rate", dup_rate, "< 0.001", dup_rate < 0.001))

    bad_version = scalar("SELECT count(*) FROM ev WHERE schema_version <> 2")
    results.append(ContractResult("non_current_schema_rows", bad_version, "== 0", bad_version == 0))

    if catalog is not None:
        con.execute("CREATE TABLE catalog(item_id VARCHAR)")
        con.executemany("INSERT INTO catalog VALUES (?)", [(i,) for i in sorted(catalog)])
        known = scalar(
            "SELECT avg(CASE WHEN c.item_id IS NULL THEN 0 ELSE 1 END) FROM ev "
            "LEFT JOIN catalog c USING (item_id) WHERE ev.event_type = 'impression'"
        )
        results.append(
            ContractResult("impression_catalog_completeness", known, "> 0.99", known > 0.99)
        )

    # Silent gaps in a day-partitioned store usually mean a stalled consumer.
    gap_days = scalar(
        """
        WITH days AS (
            SELECT range AS d FROM range(
                (SELECT min(ts)::DATE FROM ev)::TIMESTAMP,
                (SELECT max(ts)::DATE FROM ev)::TIMESTAMP + INTERVAL 1 DAY,
                INTERVAL 1 DAY)
        )
        SELECT count(*) FROM days
        WHERE d::DATE NOT IN (SELECT DISTINCT ts::DATE FROM ev)
        """
    )
    results.append(
        ContractResult("days_without_events", gap_days, "== 0", gap_days == 0, blocking=False)
    )

    orphan_outcomes = scalar(
        """
        SELECT avg(CASE WHEN i.user_id IS NULL THEN 1 ELSE 0 END)
        FROM (SELECT DISTINCT user_id, item_id FROM ev WHERE event_type <> 'impression') o
        LEFT JOIN (SELECT DISTINCT user_id, item_id FROM ev WHERE event_type = 'impression') i
          USING (user_id, item_id)
        """
    )
    results.append(
        ContractResult(
            "outcomes_without_impression_rate",
            orphan_outcomes,
            "< 0.5 (warn)",
            orphan_outcomes < 0.5,
            blocking=False,
        )
    )
    return results


def main() -> None:
    """CLI entry point: check the latest (or a named) snapshot; exit 1 on a blocking failure."""
    parser = argparse.ArgumentParser(description="Check data contracts on a snapshot")
    parser.add_argument("--root", type=Path, default=Path("data/offline"))
    parser.add_argument("--snapshot", default=None)
    parser.add_argument("--catalog", type=Path, default=Path("data/catalog.json"))
    args = parser.parse_args()

    directory = resolve_snapshot(args.root, args.snapshot)
    catalog = (
        set(json.loads(args.catalog.read_text(encoding="utf-8"))) if args.catalog.exists() else None
    )
    results = check(directory, catalog)
    failed = False
    print(f"contracts for snapshot {directory.name}")
    for r in results:
        status = "PASS" if r.passed else ("FAIL" if r.blocking else "WARN")
        failed |= r.blocking and not r.passed
        print(f"  {status}  {r.name:36s} {r.value:.6g}  ({r.threshold})")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
