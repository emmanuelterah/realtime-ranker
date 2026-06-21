"""Edge validation (DESIGN.md §5.1, §5.6).

Every raw payload becomes either a canonical ``Event`` or a ``Rejection`` with
a stable reason code. Reasons are metric labels and dead-letter keys, so they
never change meaning once shipped.

Schema evolution: consumers must handle versions ``n`` and ``n-1``. Version 1
carried ``surface`` inside ``context``; it is upgraded to version 2 here, so
nothing downstream ever sees a v1 event.
"""

from __future__ import annotations

import json
from collections import OrderedDict
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from ranker.common.schemas import Event, EventType

CURRENT_SCHEMA_VERSION = 2
SUPPORTED_SCHEMA_VERSIONS = frozenset({CURRENT_SCHEMA_VERSION - 1, CURRENT_SCHEMA_VERSION})

# Rejection reasons. Stable strings.
MALFORMED_JSON = "malformed_json"
MISSING_SCHEMA_VERSION = "missing_schema_version"
UNSUPPORTED_SCHEMA_VERSION = "unsupported_schema_version"
IMPRESSION_CONTRACT = "impression_contract"
SCHEMA_VIOLATION = "schema_violation"
UNKNOWN_ITEM = "unknown_item"
DUPLICATE = "duplicate"


@dataclass(frozen=True, slots=True)
class Rejection:
    """Why a payload was refused: a stable reason code and a human-readable detail."""

    reason: str
    detail: str


def upgrade_v1(raw: dict[str, Any]) -> dict[str, Any]:
    """Upgrade a schema v1 payload to v2 by moving ``context.surface`` to the top level."""
    out = dict(raw)
    context = dict(out.get("context") or {})
    if "surface" not in out and "surface" in context:
        out["surface"] = context.pop("surface")
    out["context"] = context
    out["schema_version"] = CURRENT_SCHEMA_VERSION
    return out


def _is_impression_contract_error(raw: dict[str, Any], exc: ValidationError) -> bool:
    """True if a validation error is the impression ``request_id``/``position`` rule."""
    if raw.get("event_type") != EventType.IMPRESSION.value:
        return False
    return any("impression events require" in str(err.get("msg", "")) for err in exc.errors())


class Validator:
    """Turns raw payloads into canonical events or rejections."""

    def __init__(self, catalog: Iterable[str] | None = None) -> None:
        """``catalog``, if given, is the set of known item ids; other items are rejected."""
        self._catalog = frozenset(catalog) if catalog is not None else None

    def parse(self, payload: bytes | str) -> Event | Rejection:
        """Decode JSON bytes or text, then validate. Never raises on bad input."""
        try:
            raw = json.loads(payload)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            return Rejection(MALFORMED_JSON, str(exc)[:200])
        if not isinstance(raw, dict):
            return Rejection(MALFORMED_JSON, f"expected an object, got {type(raw).__name__}")
        return self.validate(raw)

    def validate(self, raw: dict[str, Any]) -> Event | Rejection:
        """Validate an already-decoded payload: schema version, upgrade, model, catalog."""
        version = raw.get("schema_version")
        if version is None:
            return Rejection(MISSING_SCHEMA_VERSION, "schema_version is mandatory")
        if version not in SUPPORTED_SCHEMA_VERSIONS:
            return Rejection(UNSUPPORTED_SCHEMA_VERSION, f"schema_version={version!r}")
        if version < CURRENT_SCHEMA_VERSION:
            raw = upgrade_v1(raw)

        try:
            event = Event.model_validate(raw)
        except ValidationError as exc:
            reason = (
                IMPRESSION_CONTRACT if _is_impression_contract_error(raw, exc) else SCHEMA_VIOLATION
            )
            detail = "; ".join(
                f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in exc.errors()
            )
            return Rejection(reason, detail[:500])

        if self._catalog is not None and event.item_id not in self._catalog:
            return Rejection(UNKNOWN_ITEM, f"item_id={event.item_id}")
        return event


class Deduplicator:
    """Bounded memory of recently seen event ids.

    Catches duplicates within a run (producer retries). Duplicates across
    restarts are expected under at-least-once delivery and are removed when a
    snapshot is taken.
    """

    def __init__(self, max_size: int = 1_000_000) -> None:
        """Remember at most ``max_size`` event ids, evicting the least recently seen."""
        self._max = max_size
        self._seen: OrderedDict[str, None] = OrderedDict()

    def seen(self, event_id: str) -> bool:
        """Return True if ``event_id`` was seen before, and record it either way."""
        if event_id in self._seen:
            self._seen.move_to_end(event_id)
            return True
        self._seen[event_id] = None
        if len(self._seen) > self._max:
            self._seen.popitem(last=False)
        return False
