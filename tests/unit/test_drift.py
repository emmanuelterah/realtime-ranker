"""Tests for drift: binning, PSI, the training reference and the serving monitor."""

from __future__ import annotations

import json
import math

import numpy as np
import pytest
from prometheus_client import REGISTRY

from ranker.ranking.drift import (
    MIN_SHARE,
    SCORE,
    ClosedWindow,
    DriftReference,
    DriftWindow,
    DriftWindows,
    fit_binning,
    psi,
    worst,
)
from ranker.ranking.features import CATEGORICAL, FEATURE_NAMES
from ranker.serving.drift import DriftMonitor


def _rows(rng: np.random.Generator, n: int, shift: float = 0.0) -> np.ndarray:
    """Normal feature rows shifted by ``shift``, with small integer codes in categorical
    columns."""
    x = rng.normal(loc=shift, size=(n, len(FEATURE_NAMES)))
    for name in CATEGORICAL:
        x[:, FEATURE_NAMES.index(name)] = rng.integers(1, 4, size=n)
    return x


def _reference() -> DriftReference:
    """A reference from 20,000 standard-normal rows and uniform scores; older rows alike
    except a shifted ``item_age_days``."""
    rng = np.random.default_rng(0)
    older = _rows(rng, 20_000)
    older[:, FEATURE_NAMES.index("item_age_days")] -= 2.0
    return DriftReference.fit(_rows(rng, 20_000), rng.uniform(size=20_000), older)


def test_features_that_differ_between_old_and_new_training_rows_are_trending() -> None:
    """Only the feature shifted between older rows and the reference is trending."""
    reference = _reference()
    assert reference.trending == {"item_age_days"}
    assert "item_age_days" not in reference.stable
    assert len(reference.stable) == len(FEATURE_NAMES) - 1


def test_numeric_bins_are_deciles_of_the_reference() -> None:
    """Continuous values get nine inner edges and ten equal reference shares."""
    binning = fit_binning(np.arange(1000.0), categorical=False)
    assert binning.n_bins == 10
    np.testing.assert_allclose(binning.reference, 0.1)


def test_mass_points_collapse_to_fewer_bins() -> None:
    """Repeated quantiles share one edge, so a mostly-zero column has few bins."""
    values = np.concatenate([np.zeros(950), np.arange(1.0, 51.0)])
    binning = fit_binning(values, categorical=False)
    assert binning.n_bins < 10
    assert binning.counts(np.zeros(3))[binning.bins(np.zeros(1))[0]] == 3


def test_rare_codes_share_the_other_bin() -> None:
    """Codes under 1% of the reference, and unseen codes, fall into the last bin."""
    values = np.array([1.0] * 600 + [2.0] * 395 + [9.0] * 5)
    binning = fit_binning(values, categorical=True)
    assert binning.edges.tolist() == [1.0, 2.0]
    assert binning.bins(np.array([1.0, 2.0, 9.0, 42.0])).tolist() == [0, 1, 2, 2]


def test_psi_is_zero_for_the_reference_and_grows_with_shift() -> None:
    """Identical shares give 0; moving mass between bins gives a positive PSI."""
    reference = np.array([0.25, 0.25, 0.25, 0.25])
    assert psi(reference, np.array([25, 25, 25, 25])) == 0.0
    small = psi(reference, np.array([30, 25, 25, 20]))
    large = psi(reference, np.array([70, 10, 10, 10]))
    assert 0 < small < large
    assert math.isnan(psi(reference, np.zeros(4)))


def test_empty_bins_are_floored_not_infinite() -> None:
    """A bin empty on one side is counted at ``MIN_SHARE``."""
    value = psi(np.array([0.5, 0.5, 0.0]), np.array([0, 50, 50]))
    expected = (MIN_SHARE - 0.5) * math.log(MIN_SHARE / 0.5) + (0.5 - MIN_SHARE) * math.log(
        0.5 / MIN_SHARE
    )
    assert math.isclose(value, expected)


def test_reference_round_trips_through_json() -> None:
    """``from_json(to_json())`` bins values identically."""
    reference = _reference()
    again = DriftReference.from_json(json.loads(json.dumps(reference.to_json())))
    assert again.rows == reference.rows
    assert again.trend == pytest.approx(reference.trend)
    for a, b in zip(reference.features, again.features, strict=True):
        np.testing.assert_array_equal(a.edges, b.edges)
        np.testing.assert_array_equal(a.reference, b.reference)
        assert a.categorical == b.categorical


def test_window_psi_separates_same_and_shifted_traffic() -> None:
    """Fresh draws from the reference stay under 0.01; shifted draws exceed 0.25."""
    reference = _reference()
    rng = np.random.default_rng(1)
    same, shifted = DriftWindow(reference), DriftWindow(reference)
    for _ in range(100):
        same.add(_rows(rng, 100), rng.uniform(size=100))
        shifted.add(_rows(rng, 100, shift=1.0), rng.uniform(size=100) ** 3)
    calm, drifted = same.psi(), shifted.psi()
    assert same.requests == 100 and same.rows == 10_000
    assert max(calm.values()) < 0.01
    assert drifted["retrieval_score"] > 0.25 and drifted[SCORE] > 0.25
    assert drifted["item_category"] < 0.01
    assert worst(drifted)[0] != "item_category"


def test_windows_close_on_time_and_drop_thin_ones() -> None:
    """A window closes at the first request ``window_s`` after it opened; one with too few
    requests is dropped, and unsampled requests are not counted."""
    reference = _reference()
    windows = DriftWindows(reference, window_s=60.0, min_requests=2, sample_every=2)
    rng = np.random.default_rng(3)

    def observe(at: float) -> ClosedWindow | None:
        """Observe one request at ``at``."""
        return windows.observe(_rows(rng, 10), rng.uniform(size=10), at)

    assert [observe(t) for t in (0.0, 10.0, 20.0, 30.0)] == [None] * 4
    assert windows.current.requests == 2
    closed = observe(75.0)  # unsampled: the window stays open
    assert closed is None and windows.current.requests == 2
    closed = observe(76.0)
    assert closed is not None and (closed.start, closed.end) == (10.0, 30.0)
    assert closed.requests == 2 and closed.rows == 20
    assert windows.current.requests == 1
    observe(200.0)
    assert observe(201.0) is None and windows.dropped == 1 and windows.closed == 1


def test_monitor_exports_psi_when_a_window_closes() -> None:
    """Gauges are set from each closed window, trending features labelled as such."""
    reference = _reference()
    monitor = DriftMonitor(reference, window_s=10.0)
    rng = np.random.default_rng(2)
    count = REGISTRY.get_sample_value("ranker_drift_windows_total") or 0.0
    for at in (0.0, 1.0, 2.0):
        monitor.observe(_rows(rng, 50, shift=2.0), rng.uniform(size=50), at)
    assert monitor.last is None and monitor.info()["requests_in_window"] == 3
    monitor.observe(_rows(rng, 50), rng.uniform(size=50), 11.0)
    assert monitor.last is not None
    assert REGISTRY.get_sample_value("ranker_drift_windows_total") == count + 1
    labels = {"feature": "retrieval_score", "kind": "stable"}
    gauge = REGISTRY.get_sample_value("ranker_feature_psi", labels)
    assert gauge == pytest.approx(monitor.last.psi["retrieval_score"])
    trending = {"feature": "item_age_days", "kind": "trending"}
    assert REGISTRY.get_sample_value("ranker_feature_psi", trending) is not None
    info = monitor.info()
    assert info["requests_in_window"] == 1 and info["trending"] == ["item_age_days"]
    assert info["last"]["max_feature_psi"] > 0.25 and info["last"]["max_feature"] != "item_age_days"


def test_monitor_rejects_an_empty_window() -> None:
    """A non-positive window or a sampling interval below one is a configuration error."""
    with pytest.raises(ValueError, match="window_s"):
        DriftMonitor(_reference(), window_s=0)
    with pytest.raises(ValueError, match="sample_every"):
        DriftMonitor(_reference(), window_s=1, sample_every=0)
