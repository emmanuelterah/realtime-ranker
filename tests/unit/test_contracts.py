"""Tests for the data contracts."""

from __future__ import annotations

import json
from pathlib import Path

from ranker.ingestion.contracts import check
from ranker.ingestion.dead_letter import FileDeadLetter
from ranker.ingestion.runner import IngestionRunner
from ranker.ingestion.sources import FileSource
from ranker.ingestion.validate import Validator
from ranker.offline.snapshot import create_snapshot
from ranker.offline.store import OfflineStore


def _snapshot(tmp_path: Path, events: list[dict[str, object]]) -> Path:
    """Ingest ``events`` and return the snapshot directory."""
    src = tmp_path / "e.jsonl"
    src.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")
    root = tmp_path / "store"
    IngestionRunner(
        FileSource(src), OfflineStore(root), Validator(), FileDeadLetter(root / "d")
    ).run()
    return create_snapshot(root)[0]


def _ev(i: int, day: int, item: str = "i1", **kw: object) -> dict[str, object]:
    """An impression on day ``day`` of May 2026."""
    base: dict[str, object] = {
        "schema_version": 2,
        "event_id": f"e{i}",
        "event_type": "impression",
        "request_id": f"r{i}",
        "position": 1,
        "user_id": "u1",
        "item_id": item,
        "ts": f"2026-05-{day:02d}T00:00:00Z",
    }
    base.update(kw)
    return base


def test_contracts_pass_on_clean_data(tmp_path: Path) -> None:
    """Clean data passes every contract."""
    results = check(_snapshot(tmp_path, [_ev(1, 1), _ev(2, 2)]), catalog={"i1"})
    assert all(r.passed for r in results), results


def test_catalog_completeness_and_gaps(tmp_path: Path) -> None:
    """Unknown items fail the catalog contract; missing days only warn."""
    snap = _snapshot(tmp_path, [_ev(1, 1), _ev(2, 4, item="ghost")])
    by_name = {r.name: r for r in check(snap, catalog={"i1"})}
    assert not by_name["impression_catalog_completeness"].passed
    assert by_name["days_without_events"].value == 2
    assert by_name["days_without_events"].blocking is False
