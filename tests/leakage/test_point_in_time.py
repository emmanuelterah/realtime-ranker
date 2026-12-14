"""Point-in-time tests: no future data in fits or labels."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from helpers import impression, outcome, snapshot_from_events
from ranker.data.build_popularity import LeakageError, build_from_events
from ranker.data.synthetic import generate
from ranker.training import ranker as ranker_training
from ranker.training.baselines import PopularityModel
from ranker.training.config import EvalConfig, SplitConfig
from ranker.training.dataset import build_dataset

CFG = EvalConfig()


@pytest.fixture(name="synthetic_snapshot", scope="module")
def fixture_synthetic_snapshot(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A snapshot of synthetic data shared by the leakage tests."""
    events = list(generate(users=60, items=50, days=12, events_per_user=8, seed=5))
    return snapshot_from_events(tmp_path_factory.mktemp("leak"), events)


def test_fit_refuses_future_events() -> None:
    """A fit given an event at its as-of instant raises LeakageError."""
    as_of = datetime(2026, 5, 10, tzinfo=UTC)
    future = {"event_id": "f", "event_type": "view", "item_id": "i", "ts": as_of}
    with pytest.raises(LeakageError):
        build_from_events([future], as_of=as_of)


def test_fit_events_are_strictly_before_cutoff(synthetic_snapshot: Path) -> None:
    """fit_events never returns an event at or after the cutoff."""
    ds = build_dataset(synthetic_snapshot, CFG)
    for cutoff in (ds.boundaries.val_start, ds.boundaries.test_start):
        events = ds.fit_events(cutoff)
        assert events
        assert max(e["ts"] for e in events) < cutoff


def test_future_events_do_not_change_a_fit(tmp_path: Path) -> None:
    """Adding events after the cutoff leaves the fitted artifact unchanged."""
    base = [
        outcome(f"v{i}", "view", f"u{i % 4}", f"i{i % 3}", f"2026-05-0{1 + i % 5}T00:00:00Z")
        for i in range(30)
    ] + [impression("imp", "u0", "i0", "2026-05-01T00:00:00Z", "r0")]
    future = [
        outcome(f"f{i}", "transaction", f"u{i}", "blockbuster", "2026-05-09T00:00:00Z")
        for i in range(50)
    ]
    cutoff = datetime(2026, 5, 7, tzinfo=UTC)
    cfg = EvalConfig(splits=SplitConfig(cold_user_fraction=0.0))
    a = build_dataset(snapshot_from_events(tmp_path, base, "a"), cfg)
    b = build_dataset(snapshot_from_events(tmp_path, base + future, "b"), cfg)

    model_a, model_b = (
        PopularityModel(cfg, use_context=True),
        PopularityModel(cfg, use_context=True),
    )
    model_a.fit(a.fit_events(cutoff), cutoff)
    model_b.fit(b.fit_events(cutoff), cutoff)
    assert model_a.artifact == model_b.artifact
    assert "blockbuster" not in {r["item_id"] for r in model_b.artifact["global"]}


def test_shifting_the_cutoff_back_changes_the_fit(synthetic_snapshot: Path) -> None:
    """An earlier cutoff gives a different fit."""
    ds = build_dataset(synthetic_snapshot, CFG)
    t = ds.boundaries.test_start
    now, earlier = PopularityModel(CFG, use_context=False), PopularityModel(CFG, use_context=False)
    now.fit(ds.fit_events(t), t)
    earlier.fit(ds.fit_events(t - timedelta(days=2)), t - timedelta(days=2))
    assert now.artifact["global"] != earlier.artifact["global"]


def test_decay_reference_is_the_cutoff_not_the_wall_clock() -> None:
    """Decay is measured from ``as_of``."""
    as_of = datetime(2026, 5, 10, tzinfo=UTC)
    events = [
        {"event_id": "a", "event_type": "view", "item_id": "new", "ts": as_of - timedelta(days=1)},
        {"event_id": "b", "event_type": "view", "item_id": "old", "ts": as_of - timedelta(days=8)},
    ]
    art = build_from_events(events, as_of=as_of, half_life_days=7, built_at=as_of)
    assert art == build_from_events(events, as_of=as_of, half_life_days=7, built_at=as_of)
    scores = {r["item_id"]: r["score"] for r in art["global"]}
    assert scores["old"] == pytest.approx(0.5)


def test_splits_are_strictly_ordered_in_time(synthetic_snapshot: Path) -> None:
    """Every train impression precedes every val one, and val precedes test."""
    ds = build_dataset(synthetic_snapshot, CFG)
    rows = dict(
        (r[0], (r[1], r[2]))
        for r in ds.con.sql(
            "SELECT split, min(ts), max(ts) FROM labels WHERE split <> 'excluded' GROUP BY 1"
        ).fetchall()
    )
    assert rows["train"][1] < rows["val"][0]
    assert rows["val"][1] < rows["test"][0]


def test_cold_users_never_reach_training(synthetic_snapshot: Path) -> None:
    """Held-out users appear in no train or val rows and no fit events."""
    ds = build_dataset(synthetic_snapshot, CFG)
    assert ds.cold_users
    trained_on = {
        r[0]
        for r in ds.con.sql(
            "SELECT DISTINCT user_id FROM labels WHERE split IN ('train', 'val')"
        ).fetchall()
    }
    assert not trained_on & ds.cold_users
    fit_ids = {e["event_id"] for e in ds.fit_events(ds.boundaries.test_start)}
    cold_ids = {
        r[0]
        for r in ds.con.sql(
            "SELECT event_id FROM ev WHERE user_id IN (SELECT user_id FROM cold_users)"
        ).fetchall()
    }
    assert not fit_ids & cold_ids


def test_labels_ignore_outcomes_before_the_impression(tmp_path: Path) -> None:
    """An outcome before an impression cannot label it."""
    events = [
        outcome("pre", "transaction", "u1", "a", "2026-05-01T09:00:00Z"),
        impression("imp", "u1", "a", "2026-05-01T10:00:00Z", "r1"),
        outcome("end", "view", "u2", "b", "2026-05-04T00:00:00Z"),
    ]
    ds = build_dataset(
        snapshot_from_events(tmp_path, events), EvalConfig(splits=SplitConfig(cold_user_fraction=0))
    )
    assert ds.con.sql("SELECT label FROM labels").fetchall() == [(0,)]


def test_request_history_is_strictly_before_the_request(synthetic_snapshot: Path) -> None:
    """Every history item was interacted with before the request it is attached to."""
    ds = build_dataset(synthetic_snapshot, CFG)
    first_seen = {
        (u, i): ts
        for u, i, ts in ds.con.sql(
            "SELECT user_id, item_id, min(ts) FROM ev "
            "WHERE event_type <> 'impression' GROUP BY 1, 2"
        ).fetchall()
    }
    checked = 0
    for req in ds.requests("test", history_len=50):
        for item in req.history:
            assert first_seen[(req.user_id, item)] < req.ts
            checked += 1
    assert checked > 0


def test_retrieval_training_sees_no_future_or_cold_users(synthetic_snapshot: Path) -> None:
    """The two-tower fit gets only pre-cutoff, non-holdout events."""
    ds = build_dataset(synthetic_snapshot, CFG)
    cutoff = ds.boundaries.test_start
    events = ds.fit_events(cutoff)
    assert all(e["ts"] < cutoff for e in events)
    assert not {e["user_id"] for e in events} & ds.cold_users


def test_ranker_request_and_impression_windows(synthetic_snapshot: Path) -> None:
    """Ranker request and impression queries respect their bounds and the holdout."""
    ds = build_dataset(synthetic_snapshot, CFG)
    start, end = ds.boundaries.val_start - timedelta(days=2), ds.boundaries.val_start
    reqs = ds.requests_between(start, end)
    assert reqs
    assert all(start <= r.ts < end and not r.cold_user for r in reqs)
    impressions = ds.impressions_before(end)
    assert impressions and all(ts < end for _, ts in impressions)
    assert len(ds.impressions_before(end, include_cold=True)) > len(impressions)


@pytest.mark.parametrize("source_model", ["two_tower", "als"])
@pytest.mark.parametrize("features", ["frozen", "point_in_time"])
def test_ranker_training_is_point_in_time(
    synthetic_snapshot: Path, monkeypatch: pytest.MonkeyPatch, features: str, source_model: str
) -> None:
    """Ranker labels settle before the cutoff; candidates of either source predate the window;
    features see neither later events nor held-out users."""
    cfg = replace(CFG, ranker=replace(CFG.ranker, features=features))
    ds = build_dataset(synthetic_snapshot, cfg)
    as_of = ds.boundaries.test_start
    seen: dict[str, Any] = {}

    def fake_fit(_self, events, cutoff):  # type: ignore[no-untyped-def]
        """Record which candidate model is fitted, and on what."""
        seen["fit_cutoff"], seen["fit_max"] = cutoff, max(e["ts"] for e in events)
        seen["candidate_model"] = type(_self).__name__

    def fake_rows(requests, _retriever, source, *_):  # type: ignore[no-untyped-def]
        """Record requests and the feature source; return one dummy group."""
        seen.setdefault("requests", []).extend(requests)
        seen["source"] = source
        return ranker_training.GroupedRows(np.zeros((1, 1)), np.zeros(1), [1])

    monkeypatch.setattr(ranker_training.TwoTowerModel, "fit", fake_fit)
    monkeypatch.setattr(ranker_training.AlsModel, "fit", fake_fit)
    monkeypatch.setattr(ranker_training.GroupedRows, "build", staticmethod(fake_rows))
    monkeypatch.setattr(ranker_training, "train_ranker", lambda *a: "trained")
    model = ranker_training.RankerModel(
        cfg, [], {}, ds, PopularityModel(cfg, use_context=True), candidate_source=source_model
    )
    assert model.fit_ranker(ds.fit_events(as_of), as_of) == "trained"
    expected = {"two_tower": "TwoTowerModel", "als": "AlsModel"}[source_model]
    assert seen["candidate_model"] == expected

    window_start = seen["fit_cutoff"]
    settled = as_of - timedelta(hours=cfg.labels.window_hours)
    assert seen["fit_max"] < window_start < as_of
    requests = seen["requests"]
    assert requests and all(window_start <= r.ts < settled for r in requests)
    source = seen["source"]
    if features == "frozen":
        assert source.state.as_of == window_start.timestamp()
    else:
        events = source.events
        assert events and all(e["ts"] < settled for e in events)
        assert not {e["user_id"] for e in events} & ds.cold_users


def test_replay_before_equals_fit_events_with_impressions(synthetic_snapshot: Path) -> None:
    """The shared-stream view holds the same events, in the same order, as a fresh query."""
    ds = build_dataset(synthetic_snapshot, CFG)
    cutoff = ds.boundaries.val_start
    assert ds.replay_before(cutoff) == ds.fit_events(cutoff, impressions=True)
    assert ds.replay_stream() is ds.replay_stream()
