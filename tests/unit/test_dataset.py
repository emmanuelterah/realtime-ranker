"""Tests for label attribution, maturity and the cold-start holdout."""

from __future__ import annotations

from pathlib import Path

from helpers import impression, outcome, snapshot_from_events
from ranker.training.config import EvalConfig, LabelConfig, SplitConfig
from ranker.training.dataset import build_dataset, is_cold_user

NO_COLD = EvalConfig(splits=SplitConfig(cold_user_fraction=0.0))


def _labels(con) -> dict[str, int]:  # type: ignore[no-untyped-def]
    """Map impression id to label from a dataset's labels table."""
    return dict(con.sql("SELECT impression_id, label FROM labels ORDER BY 1").fetchall())


def test_outcome_credited_to_most_recent_prior_impression(tmp_path: Path) -> None:
    """Outcomes go to the latest earlier impression, at the best grade."""
    events = [
        impression("imp1", "u1", "a", "2026-05-01T10:00:00Z", "r1"),
        impression("imp2", "u1", "a", "2026-05-01T11:00:00Z", "r2"),
        outcome("v1", "view", "u1", "a", "2026-05-01T11:00:05Z"),
        outcome("t1", "transaction", "u1", "a", "2026-05-01T11:30:00Z"),
        outcome("late", "view", "u9", "zz", "2026-05-05T00:00:00Z"),
    ]
    ds = build_dataset(snapshot_from_events(tmp_path, events), NO_COLD)
    assert _labels(ds.con) == {"imp1": 0, "imp2": 3}


def test_an_outcome_tagged_with_a_list_is_credited_to_that_list(tmp_path: Path) -> None:
    """A view carrying an earlier list's request_id labels that list, not the latest one."""
    events = [
        impression("imp1", "u1", "a", "2026-05-01T10:00:00Z", "r1"),
        impression("imp2", "u1", "a", "2026-05-01T11:00:00Z", "r2"),
        {**outcome("v1", "view", "u1", "a", "2026-05-01T11:00:05Z"), "request_id": "r1"},
        outcome("late", "view", "u9", "zz", "2026-05-05T00:00:00Z"),
    ]
    ds = build_dataset(snapshot_from_events(tmp_path, events), NO_COLD)
    assert _labels(ds.con) == {"imp1": 1, "imp2": 0}


def test_outcome_before_impression_never_labels_it(tmp_path: Path) -> None:
    """An outcome before the impression does not count."""
    events = [
        outcome("v1", "view", "u1", "a", "2026-05-01T09:59:59Z"),
        impression("imp1", "u1", "a", "2026-05-01T10:00:00Z", "r1"),
        outcome("late", "view", "u9", "zz", "2026-05-05T00:00:00Z"),
    ]
    ds = build_dataset(snapshot_from_events(tmp_path, events), NO_COLD)
    assert _labels(ds.con) == {"imp1": 0}


def test_outcome_outside_window_is_not_credited(tmp_path: Path) -> None:
    """An outcome after the window does not count."""
    events = [
        impression("imp1", "u1", "a", "2026-05-01T10:00:00Z", "r1"),
        outcome("v1", "view", "u1", "a", "2026-05-02T10:00:01Z"),
        outcome("late", "view", "u9", "zz", "2026-05-05T00:00:00Z"),
    ]
    cfg = EvalConfig(labels=LabelConfig(window_hours=24), splits=SplitConfig(cold_user_fraction=0))
    ds = build_dataset(snapshot_from_events(tmp_path, events), cfg)
    assert _labels(ds.con) == {"imp1": 0}


def test_immature_impressions_are_dropped(tmp_path: Path) -> None:
    """Impressions younger than the window at snapshot time are excluded."""
    events = [
        impression("old", "u1", "a", "2026-05-01T00:00:00Z", "r1"),
        impression("young", "u1", "b", "2026-05-03T12:00:00Z", "r2"),
        outcome("end", "view", "u9", "zz", "2026-05-04T00:00:00Z"),
    ]
    ds = build_dataset(snapshot_from_events(tmp_path, events), NO_COLD)
    assert set(_labels(ds.con)) == {"old"}
    assert ds.stats["label_maturity"] == 0.5


def test_cold_user_hash_is_stable_and_roughly_sized() -> None:
    """The holdout is deterministic and close to the requested fraction."""
    users = [f"u{i}" for i in range(20_000)]
    cold = [u for u in users if is_cold_user(u, "salt", 0.05)]
    assert 800 < len(cold) < 1200
    assert cold == [u for u in users if is_cold_user(u, "salt", 0.05)]
    assert not any(is_cold_user(u, "salt", 0.0) for u in users[:100])
