"""Tests for implicit ALS."""

from __future__ import annotations

from datetime import UTC, datetime

import numpy as np

from ranker.training.als import AlsModel, solve_side, top_k
from ranker.training.config import AlsConfig
from ranker.training.dataset import EvalRequest


class NoFallback:
    """Fallback that records being used."""

    def __init__(self) -> None:
        """Start unused."""
        self.used = False

    def fit(self, events: list[dict], as_of: datetime) -> None:
        """No-op."""

    def rank(self, request: EvalRequest, k: int) -> list[str]:
        """Record use and return nothing."""
        del request, k
        self.used = True
        return []

    def score(self, request: EvalRequest, items: list[str]) -> list[float]:
        """Record use and return zeros."""
        del request
        self.used = True
        return [0.0] * len(items)


def _request(history: list[str]) -> EvalRequest:
    """A request with ``history`` and an empty slate."""
    return EvalRequest(
        "r",
        "u",
        "home_feed",
        "en-US",
        "mobile",
        datetime(2026, 5, 1, tzinfo=UTC),
        [],
        [],
        False,
        history,
    )


def _block_events() -> list[dict]:
    """Two user groups, each interacting only with its own items."""
    events = []
    for u in range(20):
        group = u % 2
        for i in range(5):
            events.append({"user_id": f"u{u}", "item_id": f"g{group}_i{i}", "event_type": "view"})
    return events


def test_top_k_orders_by_score_then_index() -> None:
    """Highest scores first; ties go to the lower index."""
    assert top_k(np.array([0.1, 0.9, 0.9, 0.5]), 3).tolist() == [1, 2, 3]
    assert top_k(np.array([1.0]), 5).tolist() == [0]


def test_solve_side_matches_direct_solve() -> None:
    """Batched solves equal the closed-form per-row solution."""
    rng = np.random.default_rng(0)
    fixed = rng.normal(size=(6, 3))
    rows = np.array([0, 0, 1, 2, 2, 2])
    cols = np.array([1, 4, 0, 2, 3, 5])
    conf = np.array([2.0, 3.0, 5.0, 1.5, 2.0, 4.0])
    out = solve_side(fixed, rows, cols, conf, 3, 0.1)
    for r in range(3):
        sel = rows == r
        y, c = fixed[cols[sel]], conf[sel]
        a = fixed.T @ fixed + 0.1 * np.eye(3) + (y.T * (c - 1)) @ y
        assert np.allclose(out[r], np.linalg.solve(a, (y.T * c).sum(axis=1)))


def test_folded_in_user_prefers_their_group() -> None:
    """A user with group-0 history gets group-0 items ranked first."""
    fallback = NoFallback()
    model = AlsModel(AlsConfig(factors=4, iterations=8), fallback)
    model.fit(_block_events(), datetime(2026, 5, 1, tzinfo=UTC))
    ranked = model.rank(_request(["g0_i0", "g0_i1"]), 5)
    assert all(i.startswith("g0_") for i in ranked)
    assert not fallback.used


def test_unknown_history_uses_fallback() -> None:
    """With no known history items the fallback ranks."""
    fallback = NoFallback()
    model = AlsModel(AlsConfig(factors=4, iterations=2), fallback)
    model.fit(_block_events(), datetime(2026, 5, 1, tzinfo=UTC))
    model.rank(_request(["never-seen"]), 5)
    assert fallback.used


def test_candidates_are_the_ranked_items_with_descending_scores() -> None:
    """Candidates list the same items as ``rank``, best first, with their factor scores."""
    model = AlsModel(AlsConfig(factors=4, iterations=8), NoFallback())
    model.fit(_block_events(), datetime(2026, 5, 1, tzinfo=UTC))
    request = _request(["g0_i0", "g0_i1"])
    hits = model.candidates(request, 6)
    assert hits is not None
    assert [item for item, _ in hits] == model.rank(request, 6)
    scores = [score for _, score in hits]
    assert scores == sorted(scores, reverse=True)
    assert scores == model.score(request, [item for item, _ in hits])


def test_candidates_are_none_without_known_history() -> None:
    """Without a known history item there are no candidates, and the fallback is not asked."""
    fallback = NoFallback()
    model = AlsModel(AlsConfig(factors=4, iterations=2), fallback)
    model.fit(_block_events(), datetime(2026, 5, 1, tzinfo=UTC))
    assert model.candidates(_request(["never-seen"]), 5) is None
    assert not fallback.used
