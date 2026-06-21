"""Shared helpers for P1 tests: build a store + snapshot from event dicts."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ranker.ingestion.dead_letter import FileDeadLetter
from ranker.ingestion.runner import IngestionRunner
from ranker.ingestion.sources import FileSource
from ranker.ingestion.validate import Validator
from ranker.offline.snapshot import create_snapshot
from ranker.offline.store import OfflineStore


def snapshot_from_events(tmp_path: Path, events: list[dict[str, Any]], name: str = "s") -> Path:
    """Write ``events`` to JSONL, ingest them, snapshot, and return the snapshot directory."""
    base = tmp_path / name
    base.mkdir(parents=True, exist_ok=True)
    src = base / "events.jsonl"
    src.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")
    root = base / "offline"
    IngestionRunner(
        FileSource(src), OfflineStore(root), Validator(), FileDeadLetter(root / "dlq.jsonl")
    ).run()
    return create_snapshot(root)[0]


def impression(eid: str, user: str, item: str, ts: str, request: str, pos: int = 1) -> dict:
    """A canonical impression event dict."""
    return {
        "schema_version": 2,
        "event_id": eid,
        "event_type": "impression",
        "request_id": request,
        "position": pos,
        "user_id": user,
        "item_id": item,
        "surface": "home_feed",
        "context": {"locale": "en-US"},
        "ts": ts,
    }


def outcome(eid: str, kind: str, user: str, item: str, ts: str) -> dict:
    """A canonical view, add-to-cart or transaction event dict."""
    return {
        "schema_version": 2,
        "event_id": eid,
        "event_type": kind,
        "user_id": user,
        "item_id": item,
        "surface": "home_feed",
        "context": {"locale": "en-US"},
        "ts": ts,
    }
