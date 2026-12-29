"""Online features and the in-memory store.

Every decayed counter is kept as a sum of ``2 ** ((ts - ref) / half_life)`` over
its events, against a reference instant ``ref`` fixed when the store is created.
An event's contribution is then a plain addition that never has to be rewritten,
in any order, and the value at time ``t`` is the sum times
``2 ** ((ref - t) / half_life)``. That equals the sum of ``0.5 ** (age / half_life)``
that ``FeatureState.build`` computes.
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import numpy as np

from ranker.ranking.features import (
    CART_TYPES,
    DAY_S,
    HALF_LIVES_DAYS,
    POSITIVE_TYPES,
    FeatureState,
    FeatureView,
    ItemStats,
)

# table -> (half-life in days, event types counted)
ITEM_TABLES: dict[str, tuple[float, tuple[str, ...]]] = {
    "pos_1": (1.0, POSITIVE_TYPES),
    "pos_7": (7.0, POSITIVE_TYPES),
    "pos_30": (30.0, POSITIVE_TYPES),
    "views_7": (7.0, ("view",)),
    "views_30": (30.0, ("view",)),
    "carts_30": (30.0, CART_TYPES),
    "imps_7": (7.0, ("impression",)),
}
SURFACE_TABLE = "surface_pos_7"
LOCALE_TABLE = "locale_pos_7"
TABLE_HALF_LIFE = {
    **{name: hl for name, (hl, _) in ITEM_TABLES.items()},
    SURFACE_TABLE: 7.0,
    LOCALE_TABLE: 7.0,
}
# 2 ** 1000 is near the float64 limit: a 1-day counter supports about 1000 days around ref.
MAX_REF_DISTANCE_DAYS = 900.0


def epoch(ts: datetime | float) -> float:
    """Epoch seconds of a datetime, or the number itself."""
    return ts.timestamp() if isinstance(ts, datetime) else float(ts)


def growth(ts: float, ref: float, half_life_days: float) -> float:
    """Contribution of an event at ``ts`` to a counter referenced at ``ref``."""
    days = (ts - ref) / DAY_S
    if abs(days) > MAX_REF_DISTANCE_DAYS:
        raise ValueError(f"event is {days:.0f} days from the store reference; rebuild the store")
    return 2.0 ** (days / half_life_days)


def scale(ref: float, as_of: float, half_life_days: float) -> float:
    """Factor turning a referenced counter into its decayed value at ``as_of``."""
    return 2.0 ** ((ref - as_of) / DAY_S / half_life_days)


@dataclass(frozen=True)
class UserFeatures:
    """A user's recent positive items (most recent first), positive count and last time."""

    history: tuple[str, ...]
    total: int
    last: float | None


@dataclass(frozen=True)
class EventUpdate:
    """What one event adds to the store."""

    event_id: str
    user_id: str
    item_id: str
    ts: float
    positive: bool
    counters: tuple[tuple[str, str, float], ...]  # (table, field, delta)


def event_update(event: Mapping[str, Any], ref: float) -> EventUpdate:
    """The counter deltas, first-seen time and history entry for ``event``."""
    ts = epoch(event["ts"])
    kind = str(event["event_type"])
    item = event["item_id"]
    counters = [
        (name, item, growth(ts, ref, hl))
        for name, (hl, kinds) in ITEM_TABLES.items()
        if kind in kinds
    ]
    positive = kind in POSITIVE_TYPES
    if positive:
        w7 = growth(ts, ref, 7.0)
        if event.get("surface"):
            counters.append((SURFACE_TABLE, f"{event['surface']}|{item}", w7))
        locale = (event.get("context") or {}).get("locale")
        if locale:
            counters.append((LOCALE_TABLE, f"{locale}|{item}", w7))
    return EventUpdate(
        str(event["event_id"]), str(event["user_id"]), item, ts, positive, tuple(counters)
    )


def materialize(
    tables: Mapping[str, Mapping[str, float]],
    first_seen: Mapping[str, float],
    ref: float,
    as_of: float,
) -> FeatureState:
    """A ``FeatureState`` at ``as_of`` from referenced counters; user aggregates left empty."""
    items = sorted(first_seen)
    k = {name: scale(ref, as_of, hl) for name, hl in TABLE_HALF_LIFE.items()}

    def column(name: str) -> np.ndarray:
        """One item table as decayed values in ``items`` order."""
        values = tables.get(name, {})
        return np.array([values.get(i, 0.0) for i in items], dtype=np.float64) * k[name]

    return FeatureState(
        as_of=as_of,
        item_index={item: n for n, item in enumerate(items)},
        pos={hl: column(f"pos_{int(hl)}") for hl in HALF_LIVES_DAYS},
        views_7d=column("views_7"),
        carts_30d=column("carts_30"),
        views_30d=column("views_30"),
        impressions_7d=column("imps_7"),
        first_seen=np.array([first_seen[i] for i in items], dtype=np.float64),
        surface_pos_7d={f: v * k[SURFACE_TABLE] for f, v in tables.get(SURFACE_TABLE, {}).items()},
        locale_pos_7d={f: v * k[LOCALE_TABLE] for f, v in tables.get(LOCALE_TABLE, {}).items()},
        user_total={},
        user_last={},
    )


@dataclass
class _UserRecord:
    """History entries ``(ts, event_id, item)`` oldest first, positive count and last time."""

    entries: list[tuple[float, str, str]] = field(default_factory=list)
    total: int = 0
    last: float = -math.inf


class OnlineView:
    """``FeatureView`` over a ``MemoryFeatureStore`` at one instant, decayed lazily."""

    def __init__(self, store: MemoryFeatureStore, as_of: float) -> None:
        """Read ``store`` as of epoch seconds ``as_of``."""
        self._store = store
        self._k = {name: scale(store.ref, as_of, hl) for name, hl in TABLE_HALF_LIFE.items()}

    def _value(self, table: str, key: str) -> float:
        """Decayed value of one counter."""
        return self._store.tables[table].get(key, 0.0) * self._k[table]

    def item(self, item_id: str) -> ItemStats | None:
        """Aggregates for ``item_id``; ``None`` if it has no events."""
        first = self._store.first_seen.get(item_id)
        if first is None:
            return None
        v = self._value
        return ItemStats(
            v("pos_1", item_id),
            v("pos_7", item_id),
            v("pos_30", item_id),
            v("views_7", item_id),
            v("carts_30", item_id),
            v("views_30", item_id),
            v("imps_7", item_id),
            first,
        )

    def surface_pop(self, surface: str | None, item_id: str) -> float:
        """Decayed 7-day positives for the item on ``surface``."""
        return self._value(SURFACE_TABLE, f"{surface}|{item_id}")

    def locale_pop(self, locale: str | None, item_id: str) -> float:
        """Decayed 7-day positives for the item in ``locale``."""
        return self._value(LOCALE_TABLE, f"{locale}|{item_id}")

    def user(self, user_id: str) -> tuple[int, float | None]:
        """(positive event count, last positive epoch seconds or ``None``)."""
        record = self._store.users.get(user_id)
        return (record.total, record.last) if record else (0, None)


class MemoryFeatureStore:
    """In-process online store, for offline replay and tests. Deduplicates by event id;
    ``newest`` is the time of the newest event applied."""

    def __init__(self, ref: datetime | float, history_len: int = 20) -> None:
        """Counters referenced at ``ref``; keep the last ``history_len`` positives per user."""
        self.ref = epoch(ref)
        self.history_len = history_len
        self.tables: dict[str, dict[str, float]] = {name: {} for name in TABLE_HALF_LIFE}
        self.first_seen: dict[str, float] = {}
        self.users: dict[str, _UserRecord] = {}
        self.newest: float | None = None
        self._seen: set[str] = set()

    def apply(self, event: Mapping[str, Any]) -> bool:
        """Add one event; ``False`` if its id was already applied."""
        update = event_update(event, self.ref)
        if update.event_id in self._seen:
            return False
        self._seen.add(update.event_id)
        for table, key, delta in update.counters:
            values = self.tables[table]
            values[key] = values.get(key, 0.0) + delta
        item = update.item_id
        self.first_seen[item] = min(self.first_seen.get(item, math.inf), update.ts)
        self.newest = update.ts if self.newest is None else max(self.newest, update.ts)
        if update.positive:
            record = self.users.setdefault(update.user_id, _UserRecord())
            bisect.insort(record.entries, (update.ts, update.event_id, item))
            del record.entries[: max(0, len(record.entries) - self.history_len)]
            record.total += 1
            record.last = max(record.last, update.ts)
        return True

    def apply_many_applied(self, events: Iterable[Mapping[str, Any]]) -> list[bool]:
        """Apply events in order; whether each event was newly applied."""
        return [self.apply(e) for e in events]

    def apply_all(self, events: Iterable[Mapping[str, Any]]) -> int:
        """Apply events in order; the number that were new."""
        return sum(self.apply_many_applied(events))

    def user(self, user_id: str) -> UserFeatures | None:
        """The user's online features; ``None`` if they have no positive events."""
        record = self.users.get(user_id)
        if record is None:
            return None
        history = tuple(item for _, _, item in reversed(record.entries))
        return UserFeatures(history, record.total, record.last)

    def view(self, as_of: datetime | float) -> OnlineView:
        """A lazily decayed ``FeatureView`` at ``as_of``."""
        return OnlineView(self, epoch(as_of))

    def state(self, as_of: datetime | float) -> FeatureState:
        """A materialized ``FeatureState`` at ``as_of``, including user aggregates."""
        state = materialize(self.tables, self.first_seen, self.ref, epoch(as_of))
        state.user_total = {u: r.total for u, r in self.users.items()}
        state.user_last = {u: r.last for u, r in self.users.items()}
        return state


class UserOverlay:
    """``FeatureView`` with item aggregates from ``items`` and one user's fixed aggregates."""

    def __init__(self, items: FeatureView, total: int, last: float | None) -> None:
        """Answer item lookups from ``items`` and every user lookup with (total, last)."""
        self._items = items
        self._user = (total, last)

    def item(self, item_id: str) -> ItemStats | None:
        """Aggregates for ``item_id``; ``None`` if it has no events."""
        return self._items.item(item_id)

    def surface_pop(self, surface: str | None, item_id: str) -> float:
        """Decayed 7-day positives for the item on ``surface``."""
        return self._items.surface_pop(surface, item_id)

    def locale_pop(self, locale: str | None, item_id: str) -> float:
        """Decayed 7-day positives for the item in ``locale``."""
        return self._items.locale_pop(locale, item_id)

    def user(self, user_id: str) -> tuple[int, float | None]:
        """The fixed user aggregates."""
        del user_id
        return self._user
