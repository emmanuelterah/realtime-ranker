"""Tests for the ranking metrics."""

from __future__ import annotations

import math

import pytest

from ranker.training import metrics as m


def test_ndcg_perfect_and_worst() -> None:
    """Ideal order scores 1.0; no relevant items scores 0.0."""
    gains = {"a": 3, "b": 1}
    assert m.ndcg_at_k(["a", "b", "c"], gains, 10) == pytest.approx(1.0)
    assert m.ndcg_at_k(["c", "d"], gains, 10) == 0.0
    assert m.ndcg_at_k(["a"], {}, 10) == 0.0


def test_ndcg_matches_formula() -> None:
    """NDCG matches a hand-computed value."""
    # DCG = (2^1-1)/log2(3); IDCG = (2^1-1)/log2(2)
    assert m.ndcg_at_k(["x", "a"], {"a": 1}, 10) == pytest.approx(1 / math.log2(3))


def test_ndcg_respects_k() -> None:
    """Relevant items beyond k do not count."""
    assert m.ndcg_at_k(["x", "y", "a"], {"a": 1}, 2) == 0.0


def test_recall_hit_mrr() -> None:
    """Recall, hit rate and MRR on a small example."""
    gains = {"a": 1, "b": 2}
    assert m.recall_at_k(["a", "x", "b"], gains, 2) == 0.5
    assert m.recall_at_k(["a", "x", "b"], gains, 3) == 1.0
    assert m.hit_rate_at_k(["x", "a"], gains, 1) == 0.0
    assert m.hit_rate_at_k(["x", "a"], gains, 2) == 1.0
    assert m.mrr(["x", "y", "b"], gains) == pytest.approx(1 / 3)


def test_category_entropy() -> None:
    """One category has zero entropy; two equal categories have one bit."""
    cats = {"a": "1", "b": "1", "c": "2", "d": "3"}
    assert m.category_entropy(["a", "b"], cats) == 0.0
    assert m.category_entropy(["a", "c"], cats) == pytest.approx(1.0)


def test_bootstrap_is_deterministic_and_brackets_the_mean() -> None:
    """Same seed, same interval, and it contains the mean."""
    values = [0.0, 1.0] * 50
    a = m.bootstrap_ci(values, samples=200, seed=1)
    assert a == m.bootstrap_ci(values, samples=200, seed=1)
    assert a[0] < 0.5 < a[1]


def test_ece_is_zero_when_calibrated_and_large_when_not() -> None:
    """ECE measures the gap between predicted and observed rates per bin."""
    assert m.expected_calibration_error([0.25] * 4, [1, 0, 0, 0]) == pytest.approx(0.0)
    assert m.expected_calibration_error([0.9] * 10, [0] * 10) == pytest.approx(0.9)
    assert m.expected_calibration_error([], []) == 0.0
    assert m.expected_calibration_error([1.0], [1]) == pytest.approx(0.0)


def test_paired_lift_ci_brackets_the_lift() -> None:
    """The interval contains the observed lift and is reproducible."""
    model = [1.2, 0.0, 0.6, 1.1, 0.9, 1.3] * 20
    base = [1.0, 0.0, 0.5, 1.0, 1.0, 1.0] * 20
    lo, hi = m.paired_lift_ci(model, base, samples=500, seed=1)
    lift = sum(model) / sum(base) - 1.0
    assert lo <= lift <= hi
    assert (lo, hi) == m.paired_lift_ci(model, base, samples=500, seed=1)
    assert m.paired_lift_ci([], [], samples=10, seed=1) == (0.0, 0.0)
