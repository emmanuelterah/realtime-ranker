"""Tests for the popularity artifact builder."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from ranker.data.build_popularity import build


def _write(path: Path, events: list[dict[str, object]]) -> Path:
    """Write events to ``path`` as JSONL and return the path."""
    with path.open("w", encoding="utf-8") as fh:
        for event in events:
            fh.write(json.dumps(event) + "\n")
    return path


def test_decay_and_impression_exclusion(tmp_path: Path) -> None:
    """A week-old view scores half a fresh one; impressions are ignored."""
    newest = datetime(2026, 1, 15, tzinfo=UTC)
    older = newest - timedelta(days=7)

    events = [
        {"event_type": "view", "item_id": "i_new", "user_id": "u1", "ts": newest.isoformat()},
        {"event_type": "view", "item_id": "i_old", "user_id": "u1", "ts": older.isoformat()},
        {
            "event_type": "impression",
            "item_id": "i_imp",
            "user_id": "u1",
            "ts": newest.isoformat(),
        },
    ]
    artifact = build(_write(tmp_path / "events.jsonl", events), half_life_days=7.0)

    ids = [row["item_id"] for row in artifact["global"]]
    assert ids == ["i_new", "i_old"]
    assert artifact["global"][0]["score"] == 1.0
    assert abs(artifact["global"][1]["score"] - 0.5) < 1e-6
    assert "i_imp" not in ids


def test_surface_and_locale_buckets(tmp_path: Path) -> None:
    """Context buckets are built for each surface, locale and pair."""
    ts = datetime(2026, 1, 15, tzinfo=UTC).isoformat()
    events = [
        {
            "event_type": "view",
            "item_id": "i1",
            "user_id": "u1",
            "surface": "home_feed",
            "context": {"locale": "en-US"},
            "ts": ts,
        },
        {
            "event_type": "view",
            "item_id": "i2",
            "user_id": "u2",
            "surface": "search",
            "context": {"locale": "de-DE"},
            "ts": ts,
        },
    ]
    artifact = build(_write(tmp_path / "events.jsonl", events), half_life_days=7.0)

    assert set(artifact["by_surface"]) == {"home_feed", "search"}
    assert set(artifact["by_locale"]) == {"en-US", "de-DE"}
    assert "home_feed|en-US" in artifact["by_surface_locale"]
    assert artifact["meta"]["positive_events"] == 2


def test_empty_file_is_rejected(tmp_path: Path) -> None:
    """An empty events file is an error, not an empty artifact."""
    path = tmp_path / "empty.jsonl"
    path.write_text("", encoding="utf-8")
    try:
        build(path)
    except SystemExit as exc:
        assert "no events" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected SystemExit")
