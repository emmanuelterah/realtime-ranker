"""Tests for ranker training: determinism, calibration and time splits."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from ranker.ranking.features import FEATURE_NAMES
from ranker.training.config import EvalConfig, RankerConfig
from ranker.training.dataset import EvalRequest
from ranker.training.ranker import GroupedRows, RankerModel, split_by_time, train_ranker

CFG = RankerConfig(n_estimators=40, min_data_in_leaf=5)


def _rows(seed: int, groups: int = 50, size: int = 10) -> GroupedRows:
    """Rows whose label is positive exactly when feature 0 is large."""
    rng = np.random.default_rng(seed)
    x = rng.normal(size=(groups * size, len(FEATURE_NAMES)))
    for col in ("item_category", "surface", "locale", "device"):
        x[:, FEATURE_NAMES.index(col)] = rng.integers(0, 3, size=groups * size)
    y = (x[:, 0] > 1.0).astype(np.float64)
    return GroupedRows(x, y, [size] * groups)


def test_training_is_deterministic() -> None:
    """Two runs on the same data give the same model and diagnostics."""
    a = train_ranker(_rows(1), _rows(2), CFG)
    b = train_ranker(_rows(1), _rows(2), CFG)
    assert a.booster.model_to_string() == b.booster.model_to_string()
    assert a.diagnostics == b.diagnostics


def test_model_learns_and_reports_diagnostics() -> None:
    """The informative feature dominates gain and validation NDCG is high."""
    trained = train_ranker(_rows(1), _rows(2), CFG)
    d = trained.diagnostics
    assert next(iter(d["importance_gain"])) == FEATURE_NAMES[0]
    assert d["valid_ndcg@10"] > 0.9
    assert d["train_groups"] == 50 and d["valid_groups"] == 50
    assert trained.booster.current_iteration() == d["trees"] == CFG.n_estimators


def test_calibration_tracks_positive_rate() -> None:
    """Calibrated probabilities are monotone in score and average to the positive rate."""
    valid = _rows(2)
    trained = train_ranker(_rows(1), valid, CFG)
    raw = trained.booster.predict(valid.x)
    probs = trained.calibrator(raw)
    order = np.argsort(raw)
    assert np.all(np.diff(probs[order]) >= -1e-12)
    assert abs(probs.mean() - (valid.y > 0).mean()) < 0.02


def test_split_by_time_puts_newest_in_validation() -> None:
    """Validation requests are all later than training requests."""
    t0 = datetime(2026, 5, 1, tzinfo=UTC)
    reqs = [
        EvalRequest(
            f"r{n}", "u", "home_feed", "en-US", "ios", t0 + timedelta(hours=n), [], [], False
        )
        for n in range(10)
    ][::-1]
    train, valid = split_by_time(reqs, 0.2)
    assert len(train) == 8 and len(valid) == 2
    assert max(r.ts for r in train) < min(r.ts for r in valid)
    assert split_by_time([], 0.2) == ([], [])


def test_select_and_concat_keep_groups_whole() -> None:
    """Selecting groups returns their rows intact; concatenation appends groups."""
    rows = GroupedRows(np.arange(12.0).reshape(6, 2), np.arange(6.0), [1, 2, 3])
    picked = rows.select([2, 0])
    assert picked.groups == [3, 1]
    np.testing.assert_array_equal(picked.y, [3.0, 4.0, 5.0, 0.0])
    both = picked.concat(rows.select([1]))
    assert both.groups == [3, 1, 2]
    np.testing.assert_array_equal(both.x[-2:], rows.x[1:3])


def test_unknown_candidate_source_is_rejected() -> None:
    """A ranker over a candidate model that does not exist fails at construction."""
    with pytest.raises(ValueError, match="candidate_source"):
        RankerModel(EvalConfig(), [], {}, None, None, candidate_source="bm25")  # type: ignore[arg-type]
