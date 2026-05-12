from __future__ import annotations

from pathlib import Path

import pytest

from ranker.serving.popularity import PopularityStore


def _store() -> PopularityStore:
    return PopularityStore(
        global_table=[("i1", 1.0), ("i2", 0.8), ("i3", 0.6)],
        by_surface={"home": [("i3", 1.0)]},
        by_locale={"en-US": [("i2", 1.0)]},
        by_surface_locale={"home|en-US": [("i1", 1.0)]},
        version="test",
        loaded=True,
    )


def test_most_specific_bucket_wins() -> None:
    items, bucket = _store().recommend("home", "en-US", 2)
    assert bucket == "surface_locale:home|en-US"
    assert items[0].item_id == "i1"


def test_falls_back_to_surface_and_tops_up_from_global() -> None:
    items, bucket = _store().recommend("home", "fr-FR", 2)
    assert bucket == "surface:home"
    assert items[0].item_id == "i3"
    assert len(items) == 2


def test_exclusion_is_respected() -> None:
    items, _ = _store().recommend("home", "en-US", 2, exclude=["i1"])
    ids = [item.item_id for item in items]
    assert "i1" not in ids
    assert ids == ["i3", "i2"]


def test_exclusion_can_empty_a_bucket_without_failing() -> None:
    store = PopularityStore(global_table=[("i1", 1.0)], version="t", loaded=True)
    items, bucket = store.recommend("home", "en-US", 5, exclude=["i1"])
    assert items == []
    assert bucket == "empty"


def test_missing_artifact_is_unloaded(tmp_path: Path) -> None:
    store = PopularityStore.load(tmp_path / "nope.json", allow_missing=True)
    assert store.loaded is False
    assert store.item_count == 0
    assert store.recommend("home", "en-US", 5) == ([], "empty")


def test_missing_artifact_raises_when_not_allowed(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        PopularityStore.load(tmp_path / "nope.json", allow_missing=False)


def test_load_roundtrip(tmp_path: Path) -> None:
    import json

    path = tmp_path / "popularity.json"
    path.write_text(
        json.dumps(
            {
                "version": "v1",
                "global": [{"item_id": "i1", "score": 1.0}],
                "by_surface": {"home": [{"item_id": "i2", "score": 0.5}]},
                "by_locale": {},
                "by_surface_locale": {},
                "meta": {"items": 1},
            }
        ),
        encoding="utf-8",
    )
    store = PopularityStore.load(path)
    assert store.loaded is True
    assert store.version == "v1"
    assert store.item_count == 1
    assert store.meta == {"items": 1}
