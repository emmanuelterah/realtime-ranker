"""Builders for canonical event dicts, shared by the data generators."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from typing import Any

SCHEMA_VERSION = 2
LOGGED_MODEL_VERSION = "popularity-0.1.0"


def iso(ts: datetime) -> str:
    """UTC ISO 8601 with a ``Z`` suffix."""
    return ts.astimezone(UTC).isoformat().replace("+00:00", "Z")


def impression_event(
    *,
    event_id: str,
    request_id: str,
    user_id: str,
    item_id: str,
    position: int,
    surface: str,
    context: dict[str, str],
    ts: datetime,
) -> dict[str, Any]:
    """One impression in canonical form."""
    return {
        "schema_version": SCHEMA_VERSION,
        "event_id": event_id,
        "event_type": "impression",
        "request_id": request_id,
        "user_id": user_id,
        "item_id": item_id,
        "position": position,
        "surface": surface,
        "model_version": LOGGED_MODEL_VERSION,
        "context": context,
        "ts": iso(ts),
    }


def interaction_event(
    *,
    event_id: str,
    event_type: str,
    user_id: str,
    item_id: str,
    surface: str,
    context: dict[str, str],
    ts: datetime,
) -> dict[str, Any]:
    """One view, add-to-cart or transaction in canonical form."""
    return {
        "schema_version": SCHEMA_VERSION,
        "event_id": event_id,
        "event_type": event_type,
        "user_id": user_id,
        "item_id": item_id,
        "surface": surface,
        "context": context,
        "ts": iso(ts),
    }


def distractor_slots[T](distractors: Iterable[T], target_position: int) -> Iterator[tuple[T, int]]:
    """Pair each distractor with a slot, numbering from 1 and skipping ``target_position``."""
    slot = 0
    for item in distractors:
        slot += 1
        if slot == target_position:
            slot += 1
        yield item, slot
