"""Event and API schemas."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class EventType(StrEnum):
    """The kinds of event the system records. Values are the wire strings."""

    IMPRESSION = "impression"
    VIEW = "view"
    ADD_TO_CART = "add_to_cart"
    TRANSACTION = "transaction"


POSITIVE_WEIGHTS: dict[EventType, float] = {
    EventType.VIEW: 1.0,
    EventType.ADD_TO_CART: 3.0,
    EventType.TRANSACTION: 5.0,
}


class Event(BaseModel):
    """A single immutable event. Impressions also require ``request_id`` and ``position``."""

    model_config = ConfigDict(extra="forbid")

    schema_version: int = 2
    event_id: str = Field(min_length=1, max_length=128)
    event_type: EventType
    user_id: str = Field(min_length=1, max_length=128)
    item_id: str = Field(min_length=1, max_length=128)
    ts: datetime

    request_id: str | None = Field(default=None, max_length=128)
    position: int | None = Field(default=None, ge=1, le=500)
    surface: str | None = Field(default=None, max_length=64)
    model_version: str | None = Field(default=None, max_length=128)
    context: dict[str, Any] = Field(default_factory=dict)

    @field_validator("ts")
    @classmethod
    def _ensure_utc(cls, value: datetime) -> datetime:
        """Normalise ``ts`` to UTC; naive timestamps are treated as UTC."""
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def _impression_contract(self) -> Event:
        """Require ``request_id`` and ``position`` on impressions."""
        if self.event_type is EventType.IMPRESSION:
            if not self.request_id:
                raise ValueError("impression events require request_id")
            if self.position is None:
                raise ValueError("impression events require position")
        return self


class RequestContext(BaseModel):
    """Request context: surface, device and locale."""

    model_config = ConfigDict(extra="forbid")

    surface: str = Field(default="home_feed", min_length=1, max_length=64)
    device: str = Field(default="unknown", max_length=32)
    locale: str = Field(default="en-US", max_length=16)


class RecommendRequest(BaseModel):
    """Body of ``POST /v1/recommend``. Unknown fields are rejected."""

    model_config = ConfigDict(extra="forbid")

    user_id: str = Field(min_length=1, max_length=128)
    context: RequestContext = Field(default_factory=RequestContext)
    k: int = Field(default=10, ge=1, le=50)
    exclude_items: list[str] = Field(default_factory=list, max_length=200)


class RankedItem(BaseModel):
    """One recommended item with its score in [0, 1], 1-based rank and source."""

    item_id: str
    score: float = Field(ge=0.0, le=1.0)
    rank: int = Field(ge=1)
    source: str


class RecommendResponse(BaseModel):
    """Body returned by ``POST /v1/recommend``."""

    request_id: str
    model_version: str
    items: list[RankedItem]
    fallback_used: bool
    fallback_reason: str | None = None
    latency_ms: float = Field(ge=0.0)
