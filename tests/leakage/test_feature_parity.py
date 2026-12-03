"""Online and offline features agree, and replayed features never see the request's own time."""

from __future__ import annotations

import random
from datetime import timedelta

import numpy as np
import pytest

from helpers import snapshot_from_events
from ranker.data.synthetic import generate
from ranker.online.store import MemoryFeatureStore
from ranker.ranking.features import Codes, FeatureState, feature_matrix
from ranker.training.config import EvalConfig
from ranker.training.dataset import Dataset, build_dataset
from ranker.training.ranker import ReplayFeatures, request_features

CFG = EvalConfig()


@pytest.fixture(name="dataset", scope="module")
def fixture_dataset(tmp_path_factory: pytest.TempPathFactory) -> Dataset:
    """A labeled synthetic dataset."""
    events = list(generate(users=60, items=50, days=12, events_per_user=8, seed=9))
    return build_dataset(snapshot_from_events(tmp_path_factory.mktemp("parity"), events), CFG)


def _stream(ds: Dataset) -> list[dict]:
    """Every event in the snapshot, positives and impressions, oldest first."""
    return ds.fit_events(
        ds.last_event() + timedelta(seconds=1), include_cold=True, impressions=True
    )


def test_online_store_equals_offline_features_at_each_request(dataset: Dataset) -> None:
    """At sampled requests, replayed online features and history equal the offline ones."""
    stream = _stream(dataset)
    requests = random.Random(0).sample(dataset.requests("test", 20), 15)
    for req in sorted(requests, key=lambda r: r.ts):
        before = [e for e in stream if e["ts"] < req.ts]
        store = MemoryFeatureStore(stream[0]["ts"])
        store.apply_all(before)
        offline = FeatureState.build(
            [e for e in before if e["event_type"] != "impression"],
            [(e["item_id"], e["ts"]) for e in before if e["event_type"] == "impression"],
            req.ts,
        )
        user = store.user(req.user_id)
        assert (user.history if user else ()) == tuple(req.history)
        cands = [(item, 0.5, n) for n, item in enumerate(dataset.catalog(), start=1)]
        rf = request_features(req)
        np.testing.assert_allclose(
            feature_matrix(store.view(req.ts), Codes(), {}, rf, cands),
            feature_matrix(offline, Codes(), {}, rf, cands),
            rtol=1e-9,
            atol=1e-12,
        )


def test_replay_excludes_events_at_the_request_time(dataset: Dataset) -> None:
    """An event stamped exactly at the request time is not in its features."""
    stream = _stream(dataset)
    req = dataset.requests("test", 20)[5]
    probe = {
        "event_id": "probe",
        "event_type": "transaction",
        "user_id": req.user_id,
        "item_id": "probe-item",
        "ts": req.ts,
        "surface": req.surface,
        "context": {},
    }
    events = sorted([*stream, probe], key=lambda e: (e["ts"], e["event_id"]))
    view, rf = ReplayFeatures(events, 20).features(req)
    assert view.item("probe-item") is None
    assert "probe-item" not in rf.history


def test_replay_rewinds_for_an_earlier_request(dataset: Dataset) -> None:
    """Going back in time gives the same features as a fresh replay."""
    stream = _stream(dataset)
    reqs = dataset.requests("test", 20)
    early, late = reqs[0], reqs[-1]
    replay = ReplayFeatures(stream, 20)
    replay.features(late)
    view, rf = replay.features(early)
    fresh_view, fresh_rf = ReplayFeatures(stream, 20).features(early)
    cands = [(item, 0.5, n) for n, item in enumerate(dataset.catalog(), start=1)]
    assert rf == fresh_rf
    np.testing.assert_array_equal(
        feature_matrix(view, Codes(), {}, rf, cands),
        feature_matrix(fresh_view, Codes(), {}, fresh_rf, cands),
    )
