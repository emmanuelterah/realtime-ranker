"""Tests for the RetailRocket converter."""

from __future__ import annotations

from pathlib import Path

from ranker.data.retailrocket import convert, load_catalog


def _write_csv(path: Path) -> Path:
    """Write a four-row RetailRocket events.csv to ``path``."""
    path.write_text(
        "timestamp,visitorid,event,itemid,transactionid\n"
        "1000,1,view,10,\n"
        "2000,1,addtocart,10,\n"
        "3000,2,view,20,\n"
        "4000,2,transaction,20,\n",
        encoding="utf-8",
    )
    return path


def test_convert_maps_events_and_synthesizes_impressions(tmp_path: Path) -> None:
    """Event types map correctly and each view gets an impression block."""
    events = list(convert(_write_csv(tmp_path / "events.csv"), block_size=2, seed=1))
    types = [event["event_type"] for event in events]

    assert types.count("view") == 2
    assert types.count("add_to_cart") == 1
    assert types.count("transaction") == 1
    assert types.count("impression") == 4  # one block of 2 per view

    impressions = [event for event in events if event["event_type"] == "impression"]
    assert all(event["request_id"] for event in impressions)
    assert all(event["position"] in (1, 2) for event in impressions)
    assert all(event["model_version"] == "popularity-0.1.0" for event in impressions)


def test_impressions_can_be_disabled(tmp_path: Path) -> None:
    """--no-impressions emits no impressions."""
    events = list(convert(_write_csv(tmp_path / "events.csv"), with_impressions=False))
    assert all(event["event_type"] != "impression" for event in events)


def test_limit_is_applied(tmp_path: Path) -> None:
    """--limit caps the number of raw rows converted."""
    events = list(convert(_write_csv(tmp_path / "events.csv"), limit=2))
    assert sum(event["event_type"] != "impression" for event in events) == 2


def test_load_catalog(tmp_path: Path) -> None:
    """Category ids are read from item_properties.csv."""
    path = tmp_path / "item_properties.csv"
    path.write_text(
        "timestamp,itemid,property,value\n1,10,categoryid,5\n2,20,categoryid,7\n",
        encoding="utf-8",
    )
    catalog = load_catalog(path)
    assert catalog == {"i_10": {"category_id": "5"}, "i_20": {"category_id": "7"}}
