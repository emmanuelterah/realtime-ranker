"""Tests for the event and API schemas."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from ranker.common.schemas import Event, RecommendRequest


def _event(**overrides: object) -> dict[str, object]:
    """A valid impression payload with optional overrides."""
    base: dict[str, object] = {
        "event_id": "e1",
        "event_type": "impression",
        "user_id": "u1",
        "item_id": "i1",
        "request_id": "r1",
        "position": 1,
        "ts": "2026-01-01T00:00:00Z",
    }
    base.update(overrides)
    return base


def test_impression_requires_request_id() -> None:
    """Impressions without request_id are invalid."""
    with pytest.raises(ValidationError):
        Event(**_event(request_id=None))


def test_impression_requires_position() -> None:
    """Impressions without position are invalid."""
    with pytest.raises(ValidationError):
        Event(**_event(position=None))


def test_view_does_not_require_position() -> None:
    """Non-impression events need neither field."""
    event = Event(**_event(event_type="view", request_id=None, position=None))
    assert event.position is None
    assert event.request_id is None


def test_naive_timestamp_is_coerced_to_utc() -> None:
    """A timestamp without a zone is treated as UTC."""
    event = Event(**_event(ts="2026-01-01T00:00:00"))
    assert event.ts.utcoffset() is not None
    assert event.ts.utcoffset().total_seconds() == 0  # type: ignore[union-attr]


def test_unknown_fields_are_rejected() -> None:
    """Events with unknown fields are invalid."""
    with pytest.raises(ValidationError):
        Event(**_event(surprise="value"))


def test_recommend_k_bounds() -> None:
    """k must be between 1 and 50."""
    with pytest.raises(ValidationError):
        RecommendRequest(user_id="u1", k=0)
    with pytest.raises(ValidationError):
        RecommendRequest(user_id="u1", k=51)


def test_recommend_rejects_unknown_fields() -> None:
    """Requests with unknown fields are invalid."""
    with pytest.raises(ValidationError):
        RecommendRequest(user_id="u1", nope=1)


def test_recommend_defaults() -> None:
    """Defaults: k=10, home_feed, no exclusions."""
    req = RecommendRequest(user_id="u1")
    assert req.k == 10
    assert req.context.surface == "home_feed"
    assert req.exclude_items == []
