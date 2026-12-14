"""Tests for the RetailRocket converter."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from ranker.data.retailrocket import (
    Row,
    SubsetConfig,
    collapse_repeat_views,
    convert,
    k_core,
    load_catalog,
    load_rows,
    subset_catalog,
    to_events,
)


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


def test_rows_are_sorted_by_time(tmp_path: Path) -> None:
    """Rows come back in time order whatever the file order."""
    path = tmp_path / "events.csv"
    path.write_text(
        "timestamp,visitorid,event,itemid,transactionid\n"
        "3000,1,view,10,\n1000,2,view,20,\n2000,1,addtocart,10,\n",
        encoding="utf-8",
    )
    assert [r.ts_ms for r in load_rows(path)] == [1000, 2000, 3000]


def test_collapse_repeat_views_keeps_views_after_other_items() -> None:
    """A view is dropped only when the visitor's previous event was on the same item."""
    rows = [
        Row(1, 1, "view", 10),
        Row(2, 1, "view", 10),
        Row(3, 1, "addtocart", 10),
        Row(4, 1, "view", 20),
        Row(5, 1, "view", 10),
        Row(6, 2, "view", 10),
    ]
    assert [r.ts_ms for r in collapse_repeat_views(rows)] == [1, 3, 4, 5, 6]


def test_k_core_holds_both_thresholds_and_drops_heavy_visitors() -> None:
    """Every kept visitor and item meets its minimum; visitors over the maximum are gone."""
    rows = [Row(n, 1, "view", 10 + n % 2) for n in range(4)]  # visitor 1: items 10, 11
    rows += [Row(10 + n, 2, "view", 10) for n in range(2)]  # visitor 2: item 10 only
    rows += [Row(20, 3, "view", 12)]  # visitor 3: too few events
    rows += [Row(30 + n, 4, "view", 10) for n in range(9)]  # visitor 4: too many
    kept = k_core(rows, min_user=2, min_item=3, max_user=8)

    users = Counter(r.visitor for r in kept)
    items = Counter(r.item for r in kept)
    assert set(users) == {1, 2}
    assert set(items) == {10}
    assert min(users.values()) >= 2 and min(items.values()) >= 3


def test_convert_applies_the_subset(tmp_path: Path) -> None:
    """With a subset config, only visitors and items in the core are emitted."""
    path = tmp_path / "events.csv"
    lines = [f"{1000 + n},1,view,{10 + n % 2}," for n in range(4)]
    lines += ["2000,2,view,99,"]
    path.write_text(
        "timestamp,visitorid,event,itemid,transactionid\n" + "\n".join(lines) + "\n",
        encoding="utf-8",
    )
    subset = SubsetConfig(max_user_events=10, min_user_events=2, min_item_events=2)
    events = list(convert(path, with_impressions=False, subset=subset))
    assert {e["user_id"] for e in events} == {"u_1"}
    assert {e["item_id"] for e in events} == {"i_10", "i_11"}


def test_distractors_come_only_from_items_seen_earlier() -> None:
    """Once enough items have appeared, a slate's distractors are items seen before it."""
    rows = [Row(n, 1, "view", n % 4) for n in range(4)]
    rows += [Row(10, 2, "view", 50), Row(11, 2, "view", 51), Row(12, 3, "view", 0)]
    rows += [Row(20 + n, 4, "view", 90 + n) for n in range(20)]
    events = list(to_events(rows, block_size=3, seed=3))
    slate = [
        e["item_id"]
        for e in events
        if e["event_type"] == "impression" and e["request_id"] == "req_rr_000000006"
    ]
    assert "i_0" in slate
    assert len(slate) == 3
    assert set(slate) - {"i_0"} <= {"i_1", "i_2", "i_3", "i_50", "i_51"}


def test_request_ids_are_unique_for_simultaneous_views() -> None:
    """Two views by one visitor in the same millisecond get separate requests."""
    rows = [Row(5, 1, "view", 10), Row(5, 1, "view", 11), Row(6, 2, "view", 12)]
    events = list(to_events(rows, block_size=2, seed=0))
    impressions = [e for e in events if e["event_type"] == "impression"]
    assert len({e["event_id"] for e in impressions}) == len(impressions) == 6


def test_convert_is_deterministic(tmp_path: Path) -> None:
    """The same input and seed give identical events."""
    path = _write_csv(tmp_path / "events.csv")
    assert list(convert(path, seed=5)) == list(convert(path, seed=5))


def test_load_catalog(tmp_path: Path) -> None:
    """Category ids are read from item_properties.csv."""
    path = tmp_path / "item_properties.csv"
    path.write_text(
        "timestamp,itemid,property,value\n1,10,categoryid,5\n2,20,categoryid,7\n",
        encoding="utf-8",
    )
    catalog = load_catalog(path)
    assert catalog == {"i_10": {"category_id": "5"}, "i_20": {"category_id": "7"}}


def test_load_catalog_keeps_the_earliest_category_across_files(tmp_path: Path) -> None:
    """When an item's category changes, the earliest value wins, whichever file holds it."""
    first = tmp_path / "part1.csv"
    second = tmp_path / "part2.csv"
    first.write_text(
        "timestamp,itemid,property,value\n9,10,categoryid,8\n1,10,available,1\n",
        encoding="utf-8",
    )
    second.write_text("timestamp,itemid,property,value\n3,10,categoryid,5\n", encoding="utf-8")
    assert load_catalog(first, second) == {"i_10": {"category_id": "5"}}


def test_subset_catalog_lists_every_item() -> None:
    """Items without a known category still get a catalog entry."""
    catalog = subset_catalog(["i_1", "i_2"], {"i_1": {"category_id": "4"}, "i_3": {}})
    assert catalog == {"i_1": {"category_id": "4"}, "i_2": {}}
