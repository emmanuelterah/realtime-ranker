"""Tests for ranker features and their feature state."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from ranker.ranking.features import (
    FEATURE_NAMES,
    MISSING,
    Codes,
    FeatureState,
    RequestFeatures,
    feature_matrix,
)

T0 = datetime(2026, 5, 1, tzinfo=UTC)
AS_OF = T0 + timedelta(days=10)


def _event(eid: str, kind: str, user: str, item: str, days: float) -> dict:
    """A positive event ``days`` after ``T0``."""
    return {
        "event_id": eid,
        "event_type": kind,
        "user_id": user,
        "item_id": item,
        "ts": T0 + timedelta(days=days),
        "surface": "home_feed",
        "context": {"locale": "en-US", "device": "ios"},
    }


EVENTS = [
    _event("e1", "view", "u1", "a", 1),
    _event("e2", "add_to_cart", "u1", "a", 2),
    _event("e3", "view", "u2", "b", 9),
    _event("e4", "transaction", "u2", "a", 9.5),
]
CODES = Codes.build(
    {"item_category": ["c1", "c2"], "surface": ["home_feed"], "locale": ["en-US"], "device": []}
)
CATEGORIES = {"a": "c1", "b": "c2"}


def _column(rows: np.ndarray, name: str) -> np.ndarray:
    """One feature column."""
    return rows[:, FEATURE_NAMES.index(name)]


def _request(history: tuple[str, ...] = ("b", "a", "b")) -> RequestFeatures:
    """A request for u1 on home_feed one day after ``AS_OF``."""
    return RequestFeatures("u1", "home_feed", "en-US", "ios", AS_OF + timedelta(days=1), history)


def test_state_refuses_events_at_or_after_as_of() -> None:
    """An event at the cutoff raises."""
    with pytest.raises(ValueError):
        FeatureState.build([*EVENTS, _event("f", "view", "u1", "a", 10)], [], AS_OF)
    with pytest.raises(ValueError):
        FeatureState.build(EVENTS, [("a", AS_OF)], AS_OF)


def test_features_ignore_what_happens_after_the_state() -> None:
    """Rows depend on the frozen state, so later events cannot change them."""
    state = FeatureState.build(EVENTS, [("a", T0)], AS_OF)
    before = feature_matrix(state, CODES, CATEGORIES, _request(), [("a", 0.5, 1), ("b", 0.2, 2)])
    later = [*EVENTS, _event("f", "transaction", "u1", "b", 10.5)]
    again = FeatureState.build([e for e in later if e["ts"] < AS_OF], [("a", T0)], AS_OF)
    after = feature_matrix(again, CODES, CATEGORIES, _request(), [("a", 0.5, 1), ("b", 0.2, 2)])
    np.testing.assert_array_equal(before, after)


def test_popularity_decays_from_the_state_instant() -> None:
    """Decayed counts use the state's as-of, and shorter half-lives decay faster."""
    state = FeatureState.build(EVENTS, [], AS_OF)
    rows = feature_matrix(state, CODES, CATEGORIES, _request(), [("a", 0.0, 1)])
    pop_1d, pop_7d, pop_30d = (_column(rows, f"item_pop_{d}")[0] for d in ("1d", "7d", "30d"))
    assert 0 < pop_1d < pop_7d < pop_30d < 3
    assert pop_1d == pytest.approx(0.5**9 + 0.5**8 + 0.5**0.5)


def test_history_and_user_features() -> None:
    """History position, count, category share and user totals."""
    state = FeatureState.build(EVENTS, [], AS_OF)
    rows = feature_matrix(
        state, CODES, CATEGORIES, _request(), [("a", 0.5, 1), ("b", 0.2, 2), ("new", 0.1, 3)]
    )
    assert list(_column(rows, "item_in_history")) == [1, 1, 0]
    assert list(_column(rows, "item_history_position")) == [1, 0, MISSING]
    assert list(_column(rows, "user_item_count")) == [1, 2, 0]
    assert list(_column(rows, "user_category_share")) == pytest.approx([1 / 3, 2 / 3, 0])
    assert list(_column(rows, "user_top_category_match")) == [0, 1, 0]
    assert set(_column(rows, "user_total_positives")) == {2}
    assert _column(rows, "user_hours_since_last")[0] == pytest.approx(9 * 24)
    assert list(_column(rows, "retrieval_rank")) == [1, 2, 3]


def test_unknown_items_and_values_get_defaults() -> None:
    """An item outside the state, and unseen categories, get neutral values."""
    state = FeatureState.build(EVENTS, [], AS_OF)
    req = RequestFeatures("ghost", "new_surface", None, None, AS_OF, ())
    row = feature_matrix(state, CODES, CATEGORIES, req, [("zz", 0.1, 1)])[0]
    named = dict(zip(FEATURE_NAMES, row, strict=True))
    assert named["item_pop_7d"] == 0
    assert named["item_age_days"] == MISSING
    assert named["user_hours_since_last"] == MISSING
    assert named["surface"] == named["locale"] == named["item_category"] == 0
    assert np.isfinite(row).all()
