"""Tests for the in-memory online feature store and its decay arithmetic."""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from ranker.online.store import (
    MemoryFeatureStore,
    UserFeatures,
    UserOverlay,
    event_update,
    growth,
)
from ranker.ranking.features import (
    FEATURE_NAMES,
    Codes,
    FeatureState,
    RequestFeatures,
    feature_matrix,
)

T0 = datetime(2026, 5, 1, tzinfo=UTC)
KINDS = ("impression", "impression", "view", "view", "add_to_cart", "transaction")


def _event(n: int, rng: random.Random) -> dict:
    """A random event within 20 days of ``T0``."""
    return {
        "event_id": f"e{n:05d}",
        "event_type": rng.choice(KINDS),
        "user_id": f"u{rng.randrange(8)}",
        "item_id": f"i{rng.randrange(15)}",
        "ts": T0 + timedelta(seconds=rng.randrange(20 * 86_400)),
        "surface": rng.choice(["home_feed", "pdp", None]),
        "context": {"locale": rng.choice(["en-US", "fr-FR"])},
    }


EVENTS = sorted(
    (_event(n, random.Random(n)) for n in range(400)), key=lambda e: (e["ts"], e["event_id"])
)
AS_OF = T0 + timedelta(days=21)


def _offline_state(events: list[dict], as_of: datetime) -> FeatureState:
    """``FeatureState.build`` over the same events, split as training splits them."""
    positives = [e for e in events if e["event_type"] != "impression"]
    impressions = [(e["item_id"], e["ts"]) for e in events if e["event_type"] == "impression"]
    return FeatureState.build(positives, impressions, as_of)


def _rows(view, history: tuple[str, ...]) -> np.ndarray:  # type: ignore[no-untyped-def]
    """Feature rows for every item, for user u1 on home_feed."""
    request = RequestFeatures("u1", "home_feed", "en-US", "ios", AS_OF, history)
    items = [(f"i{n}", 0.5, n + 1) for n in range(16)]
    return feature_matrix(view, Codes(), {}, request, items)


def test_growth_times_scale_is_the_offline_decay() -> None:
    """A referenced counter decays exactly like ``0.5 ** (age / half_life)``."""
    store = MemoryFeatureStore(T0)
    store.apply(EVENTS[0] | {"event_type": "view"})
    age_days = (AS_OF - EVENTS[0]["ts"]).total_seconds() / 86_400
    stats = store.view(AS_OF).item(EVENTS[0]["item_id"])
    assert stats is not None
    assert stats.pop_7d == pytest.approx(0.5 ** (age_days / 7.0), rel=1e-12)


def test_memory_store_matches_offline_state() -> None:
    """Every feature equals what ``FeatureState.build`` computes from the same events."""
    store = MemoryFeatureStore(T0)
    store.apply_all(EVENTS)
    offline = _offline_state(EVENTS, AS_OF)
    history = store.user("u1").history  # type: ignore[union-attr]
    np.testing.assert_allclose(
        _rows(store.view(AS_OF), history), _rows(offline, history), rtol=1e-9, atol=1e-12
    )
    np.testing.assert_allclose(
        _rows(store.state(AS_OF), history), _rows(offline, history), rtol=1e-9, atol=1e-12
    )


def test_arrival_order_does_not_matter() -> None:
    """Shuffled delivery leaves the same counters and histories."""
    ordered, shuffled = MemoryFeatureStore(T0), MemoryFeatureStore(T0)
    ordered.apply_all(EVENTS)
    events = list(EVENTS)
    random.Random(1).shuffle(events)
    shuffled.apply_all(events)
    np.testing.assert_allclose(_rows(ordered.view(AS_OF), ()), _rows(shuffled.view(AS_OF), ()))
    assert all(ordered.user(f"u{n}") == shuffled.user(f"u{n}") for n in range(8))


def test_redelivered_events_are_ignored() -> None:
    """An event id applies once."""
    store = MemoryFeatureStore(T0)
    assert store.apply_all(EVENTS) == len(EVENTS)
    before = _rows(store.view(AS_OF), ())
    assert store.apply_all(EVENTS[:50]) == 0
    np.testing.assert_array_equal(before, _rows(store.view(AS_OF), ()))


def test_apply_many_applied_reports_each_event() -> None:
    """Each event's flag says whether that event was newly applied."""
    store = MemoryFeatureStore(T0)
    assert store.apply_many_applied([EVENTS[0], EVENTS[1], EVENTS[0]]) == [True, True, False]
    assert store.apply_all(EVENTS[:2]) == 0


def test_history_is_most_recent_first_and_capped() -> None:
    """History keeps the newest positives, newest first, ties broken by event id."""
    store = MemoryFeatureStore(T0, history_len=3)
    when = T0 + timedelta(days=1)
    for eid, item, days in [("a", "i1", 1), ("c", "i3", 3), ("b", "i2", 2), ("d", "i4", 0)]:
        store.apply(
            {"event_id": eid, "event_type": "view", "user_id": "u", "item_id": item}
            | {"ts": T0 + timedelta(days=days)}
        )
    store.apply(
        {"event_id": "z", "event_type": "view", "user_id": "u", "item_id": "i9", "ts": when}
    )
    store.apply(
        {"event_id": "imp", "event_type": "impression", "user_id": "u", "item_id": "x", "ts": when}
    )
    user = store.user("u")
    assert user == UserFeatures(("i3", "i2", "i9"), 5, (T0 + timedelta(days=3)).timestamp())
    assert store.user("nobody") is None


def test_impressions_count_toward_exposure_not_history() -> None:
    """An impression adds exposure and first-seen time but no positive."""
    update = event_update(
        {"event_id": "x", "event_type": "impression", "user_id": "u", "item_id": "i", "ts": T0},
        T0.timestamp(),
    )
    assert not update.positive
    assert [table for table, _, _ in update.counters] == ["imps_7"]


def test_events_too_far_from_the_reference_are_refused() -> None:
    """Counters would overflow; the store must be rebuilt instead."""
    with pytest.raises(ValueError, match="rebuild"):
        growth(T0.timestamp() + 1000 * 86_400, T0.timestamp(), 1.0)


def test_user_overlay_replaces_only_user_aggregates() -> None:
    """Item lookups pass through; user lookups return the fixed values."""
    store = MemoryFeatureStore(T0)
    store.apply_all(EVENTS)
    view = store.view(AS_OF)
    overlay = UserOverlay(view, 42, 1.5)
    assert overlay.user("anyone") == (42, 1.5)
    assert overlay.item("i1") == view.item("i1")
    assert overlay.surface_pop("home_feed", "i1") == view.surface_pop("home_feed", "i1")
    rows = _rows(overlay, ())
    assert set(rows[:, FEATURE_NAMES.index("user_total_positives")]) == {42}


def test_newest_is_the_latest_event_time_whatever_the_order() -> None:
    """``newest`` tracks the maximum event time applied, not the last one."""
    store = MemoryFeatureStore(T0)
    assert store.newest is None
    store.apply_all(reversed(EVENTS))
    assert store.newest == max(e["ts"] for e in EVENTS).timestamp()
