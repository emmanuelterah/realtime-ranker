"""Ranker features.

Every feature is a function of three things: a ``FeatureView`` of item and user
aggregates (a ``FeatureState`` frozen at a cutoff, or the online store), the
request (its history, context and time), and one candidate with its retrieval
score and rank. Training, offline evaluation and serving all call
``feature_matrix`` with these inputs, so there is one implementation.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, NamedTuple, Protocol

import numpy as np

DAY_S = 86_400.0
HALF_LIVES_DAYS = (1.0, 7.0, 30.0)
MISSING = -1.0

FEATURE_NAMES: tuple[str, ...] = (
    "retrieval_score",
    "retrieval_rank",
    "item_pop_1d",
    "item_pop_7d",
    "item_pop_30d",
    "item_impressions_7d",
    "item_view_rate_7d",
    "item_cart_rate_30d",
    "item_age_days",
    "item_surface_pop_7d",
    "item_locale_pop_7d",
    "item_category",
    "user_history_len",
    "user_total_positives",
    "user_hours_since_last",
    "user_category_share",
    "user_top_category_match",
    "item_in_history",
    "item_history_position",
    "user_item_count",
    "surface",
    "locale",
    "device",
    "hour_of_day",
)
CATEGORICAL: tuple[str, ...] = ("item_category", "surface", "locale", "device")
POSITIVE_TYPES = ("view", "add_to_cart", "transaction")
CART_TYPES = ("add_to_cart", "transaction")


def _epoch(ts: datetime) -> float:
    """Seconds since the Unix epoch."""
    return ts.timestamp()


def _decay(age_s: float, half_life_days: float) -> float:
    """Weight of an event ``age_s`` seconds old under exponential decay."""
    return 0.5 ** (max(age_s, 0.0) / (half_life_days * DAY_S))


class ItemStats(NamedTuple):
    """Decayed item aggregates at one instant; ``first_seen`` is epoch seconds."""

    pop_1d: float
    pop_7d: float
    pop_30d: float
    views_7d: float
    carts_30d: float
    views_30d: float
    impressions_7d: float
    first_seen: float


class FeatureView(Protocol):
    """Item and user aggregates that ``feature_matrix`` reads."""

    def item(self, item_id: str) -> ItemStats | None:
        """Aggregates for ``item_id``; ``None`` if it has no events."""

    def surface_pop(self, surface: str | None, item_id: str) -> float:
        """Decayed 7-day positives for the item on ``surface``."""

    def locale_pop(self, locale: str | None, item_id: str) -> float:
        """Decayed 7-day positives for the item in ``locale``."""

    def user(self, user_id: str) -> tuple[int, float | None]:
        """(positive event count, last positive epoch seconds or ``None``)."""


@dataclass
class Codes:
    """Integer codes for categorical features; 0 is unknown."""

    values: dict[str, dict[str, int]] = field(default_factory=dict)

    @classmethod
    def build(cls, columns: dict[str, Iterable[str]]) -> Codes:
        """Assign codes 1.. to the sorted distinct values of each column."""
        return cls(
            {
                name: {v: n + 1 for n, v in enumerate(sorted(set(vals)))}
                for name, vals in columns.items()
            }
        )

    def code(self, column: str, value: str | None) -> float:
        """Code for ``value`` in ``column``; 0 if unknown."""
        if value is None:
            return 0.0
        return float(self.values.get(column, {}).get(value, 0))


@dataclass
class FeatureState:
    """Item and user aggregates as of one instant, built only from earlier events."""

    as_of: float
    item_index: dict[str, int]
    pos: dict[float, np.ndarray]
    views_7d: np.ndarray
    carts_30d: np.ndarray
    views_30d: np.ndarray
    impressions_7d: np.ndarray
    first_seen: np.ndarray
    surface_pos_7d: dict[str, float]
    locale_pos_7d: dict[str, float]
    user_total: dict[str, int]
    user_last: dict[str, float]

    @classmethod
    def build(
        cls,
        positives: Sequence[dict[str, Any]],
        impressions: Sequence[tuple[str, datetime]],
        as_of: datetime,
    ) -> FeatureState:
        """Aggregate events strictly before ``as_of``. Raises ``ValueError`` on a later event."""
        items = sorted({e["item_id"] for e in positives} | {i for i, _ in impressions})
        n = len(items)
        state = cls(
            as_of=_epoch(as_of),
            item_index={item: i for i, item in enumerate(items)},
            pos={hl: np.zeros(n) for hl in HALF_LIVES_DAYS},
            views_7d=np.zeros(n),
            carts_30d=np.zeros(n),
            views_30d=np.zeros(n),
            impressions_7d=np.zeros(n),
            first_seen=np.full(n, math.inf),
            surface_pos_7d={},
            locale_pos_7d={},
            user_total={},
            user_last={},
        )
        for e in positives:
            state._add_positive(e)
        for item, when in impressions:
            state._add_impression(item, when)
        return state

    def item(self, item_id: str) -> ItemStats | None:
        """Aggregates for ``item_id``; ``None`` if it has no events."""
        i = self.item_index.get(item_id)
        if i is None:
            return None
        return ItemStats(
            float(self.pos[1.0][i]),
            float(self.pos[7.0][i]),
            float(self.pos[30.0][i]),
            float(self.views_7d[i]),
            float(self.carts_30d[i]),
            float(self.views_30d[i]),
            float(self.impressions_7d[i]),
            float(self.first_seen[i]),
        )

    def surface_pop(self, surface: str | None, item_id: str) -> float:
        """Decayed 7-day positives for the item on ``surface``."""
        return self.surface_pos_7d.get(f"{surface}|{item_id}", 0.0)

    def locale_pop(self, locale: str | None, item_id: str) -> float:
        """Decayed 7-day positives for the item in ``locale``."""
        return self.locale_pos_7d.get(f"{locale}|{item_id}", 0.0)

    def user(self, user_id: str) -> tuple[int, float | None]:
        """(positive event count, last positive epoch seconds or ``None``)."""
        return self.user_total.get(user_id, 0), self.user_last.get(user_id)

    def _age(self, ts: float, what: str) -> float:
        """Seconds from ``ts`` to the state instant. Raises ``ValueError`` if not earlier."""
        if ts >= self.as_of:
            raise ValueError(f"{what} is not before as_of")
        return self.as_of - ts

    def _add_positive(self, e: dict[str, Any]) -> None:
        """Count one positive event."""
        ts = _epoch(e["ts"])
        age = self._age(ts, f"event {e.get('event_id')}")
        i = self.item_index[e["item_id"]]
        for hl in HALF_LIVES_DAYS:
            self.pos[hl][i] += _decay(age, hl)
        w7, w30 = _decay(age, 7.0), _decay(age, 30.0)
        if e["event_type"] == "view":
            self.views_7d[i] += w7
            self.views_30d[i] += w30
        if e["event_type"] in CART_TYPES:
            self.carts_30d[i] += w30
        self.first_seen[i] = min(self.first_seen[i], ts)
        if e.get("surface"):
            key = f"{e['surface']}|{e['item_id']}"
            self.surface_pos_7d[key] = self.surface_pos_7d.get(key, 0.0) + w7
        locale = (e.get("context") or {}).get("locale")
        if locale:
            key = f"{locale}|{e['item_id']}"
            self.locale_pos_7d[key] = self.locale_pos_7d.get(key, 0.0) + w7
        user = e["user_id"]
        self.user_total[user] = self.user_total.get(user, 0) + 1
        self.user_last[user] = max(self.user_last.get(user, ts), ts)

    def _add_impression(self, item: str, when: datetime) -> None:
        """Count one impression."""
        ts = _epoch(when)
        i = self.item_index[item]
        self.impressions_7d[i] += _decay(self._age(ts, "impression"), 7.0)
        self.first_seen[i] = min(self.first_seen[i], ts)


@dataclass(frozen=True)
class RequestFeatures:
    """What is known about a request when it is ranked."""

    user_id: str
    surface: str | None
    locale: str | None
    device: str | None
    ts: datetime
    history: tuple[str, ...]  # most recent first


def feature_matrix(
    view: FeatureView,
    codes: Codes,
    categories: dict[str, str],
    request: RequestFeatures,
    candidates: Sequence[tuple[str, float, int]],
) -> np.ndarray:
    """One row of ``FEATURE_NAMES`` per (item, retrieval score, retrieval rank) candidate."""
    t = _epoch(request.ts)
    history = list(request.history)
    history_cats = Counter(categories.get(h) for h in history if categories.get(h) is not None)
    top_category = min(history_cats, key=lambda c: (-history_cats[c], c)) if history_cats else None
    history_counts = Counter(history)
    first_pos: dict[str, int] = {}
    for n, item in enumerate(history):
        first_pos.setdefault(item, n)
    user_total, last = view.user(request.user_id)
    user_hours = (t - last) / 3600.0 if last is not None else MISSING

    rows = np.empty((len(candidates), len(FEATURE_NAMES)), dtype=np.float64)
    for r, (item, score, rank) in enumerate(candidates):
        stats = view.item(item)
        category = categories.get(item)
        rows[r] = (
            score,
            rank,
            *_item_columns(stats, t),
            view.surface_pop(request.surface, item),
            view.locale_pop(request.locale, item),
            codes.code("item_category", category),
            len(history),
            user_total,
            user_hours,
            history_cats[category] / len(history) if history and category is not None else 0.0,
            1.0 if category is not None and category == top_category else 0.0,
            1.0 if item in history_counts else 0.0,
            first_pos.get(item, MISSING),
            history_counts.get(item, 0),
            codes.code("surface", request.surface),
            codes.code("locale", request.locale),
            codes.code("device", request.device),
            request.ts.hour,
        )
    return rows


def _item_columns(stats: ItemStats | None, t: float) -> tuple[float, ...]:
    """Popularity, exposure, rate and age columns for one item at epoch ``t``."""
    if stats is None:
        return (0.0, 0.0, 0.0, 0.0, 1.0 / 10.0, MISSING, MISSING)
    return (
        stats.pop_1d,
        stats.pop_7d,
        stats.pop_30d,
        stats.impressions_7d,
        (stats.views_7d + 1.0) / (stats.impressions_7d + 10.0),
        (stats.carts_30d + 0.1) / (stats.views_30d + 1.0),
        (t - stats.first_seen) / DAY_S if math.isfinite(stats.first_seen) else MISSING,
    )
