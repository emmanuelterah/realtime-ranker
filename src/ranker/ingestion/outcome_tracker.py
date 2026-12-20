"""Online outcome counts per model version, from impressions and later interactions.

The rule matches the offline report in ``ranker.offline.outcomes``: a view, add-to-cart
or purchase tagged with the ``request_id`` of a list that showed the item counts for
that impression; any other counts for the user's latest impression of the item at or
before it. It is a click if it falls within the click window and, for a purchase, a
conversion if it falls within the conversion window. A list (one ``request_id``) is
clicked or converted if any of its impressions is.
"""

from __future__ import annotations

from collections import Counter, OrderedDict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from ranker.common.metrics import OUTCOME_ATTRIBUTION, OUTCOME_EVICTIONS, OUTCOMES

UNKNOWN_VERSION = "unknown"
OTHER_VERSION = "other"
OUTCOME_TYPES = frozenset({"view", "add_to_cart", "transaction"})


@dataclass(slots=True)
class _Touch:
    """One impression: an item shown to a user in a list."""

    user: str
    version: str
    request_id: str
    ts: float
    clicked: bool = False
    converted: bool = False


@dataclass(slots=True)
class _List:
    """One served list, as its impressions arrive."""

    version: str
    ts: float
    clicked: bool = False
    converted: bool = False


class OutcomeTracker:
    """Counts shown, clicked and converted impressions and lists per model version.

    State is kept for one conversion window of event time behind the newest event seen,
    and for at most ``max_tracked`` impressions and as many lists; older entries are
    dropped and counted as evictions.
    """

    def __init__(
        self,
        click_window_s: float,
        conversion_window_s: float,
        *,
        max_tracked: int = 1_000_000,
        max_versions: int = 20,
    ) -> None:
        """Track with the given windows (seconds) and limits; versions past the limit
        are counted as ``other``."""
        if click_window_s < 0 or conversion_window_s < 0:
            raise ValueError("outcome windows must be non-negative")
        self._click_s = click_window_s
        self._conversion_s = conversion_window_s
        self._horizon_s = max(click_window_s, conversion_window_s)
        self._max_tracked = max_tracked
        self._max_versions = max_versions
        self._versions: set[str] = set()
        # Impressions by (request_id, item), oldest first, and each (user, item)'s latest.
        self._touches: OrderedDict[tuple[str, str], _Touch] = OrderedDict()
        self._latest: dict[tuple[str, str], tuple[str, str]] = {}
        self._lists: OrderedDict[str, _List] = OrderedDict()
        self._watermark = float("-inf")
        self.counts: Counter[tuple[str, str, str]] = Counter()

    @property
    def tracked(self) -> int:
        """Impressions currently held."""
        return len(self._touches)

    def observe_many(self, events: Iterable[Mapping[str, Any]]) -> None:
        """Observe events in stream order."""
        for event in events:
            self.observe(event)

    def observe(self, event: Mapping[str, Any]) -> None:
        """Record an impression, or credit an interaction to the impression it follows."""
        kind = str(event["event_type"])
        ts = _seconds(event["ts"])
        user, item = str(event["user_id"]), str(event["item_id"])
        if kind == "impression":
            self._impression(user, item, event, ts)
        elif kind in OUTCOME_TYPES:
            self._outcome(user, item, str(event.get("request_id") or ""), kind, ts)
        if ts > self._watermark:
            self._watermark = ts
            self._expire()

    def _impression(self, user: str, item: str, event: Mapping[str, Any], ts: float) -> None:
        """Start tracking an impression and, on its first impression, its list."""
        version = self._version(event.get("model_version"))
        request_id = str(event.get("request_id") or "")
        key = (request_id, item)
        self._touches[key] = _Touch(user, version, request_id, ts)
        self._touches.move_to_end(key)
        self._latest[(user, item)] = key
        self._count(version, "impression", "shown")
        if request_id not in self._lists:
            self._lists[request_id] = _List(version, ts)
            self._count(version, "list", "shown")
        self._trim()

    def _credited(self, user: str, item: str, request_id: str, ts: float) -> _Touch | None:
        """The impression an interaction counts for, counting how it was found."""
        method = "last_touch"
        if request_id:
            tagged = self._touches.get((request_id, item))
            if tagged is not None and tagged.user == user and ts >= tagged.ts:
                OUTCOME_ATTRIBUTION.labels("list").inc()
                return tagged
            method = "fallback"
        key = self._latest.get((user, item))
        touch = self._touches.get(key) if key is not None else None
        if touch is None or ts < touch.ts:
            OUTCOME_ATTRIBUTION.labels("none").inc()
            return None
        OUTCOME_ATTRIBUTION.labels(method).inc()
        return touch

    def _outcome(self, user: str, item: str, request_id: str, kind: str, ts: float) -> None:
        """Credit an interaction to its impression, within the windows."""
        touch = self._credited(user, item, request_id, ts)
        if touch is None:
            return
        delay = ts - touch.ts
        listed = self._lists.get(touch.request_id)
        if delay <= self._click_s and not touch.clicked:
            touch.clicked = True
            self._count(touch.version, "impression", "clicked")
            if listed is not None and not listed.clicked:
                listed.clicked = True
                self._count(listed.version, "list", "clicked")
        if kind == "transaction" and delay <= self._conversion_s and not touch.converted:
            touch.converted = True
            self._count(touch.version, "impression", "converted")
            if listed is not None and not listed.converted:
                listed.converted = True
                self._count(listed.version, "list", "converted")

    def _version(self, raw: object) -> str:
        """The version label for an impression, capped at ``max_versions`` distinct ones."""
        version = str(raw) if raw else UNKNOWN_VERSION
        if version in self._versions:
            return version
        if len(self._versions) >= self._max_versions:
            return OTHER_VERSION
        self._versions.add(version)
        return version

    def _count(self, version: str, unit: str, outcome: str) -> None:
        """Increment the metric and the in-process count."""
        OUTCOMES.labels(version, unit, outcome).inc()
        self.counts[(version, unit, outcome)] += 1

    def _expire(self) -> None:
        """Drop entries older than the longer window behind the watermark."""
        cutoff = self._watermark - self._horizon_s
        while self._touches:
            key, touch = next(iter(self._touches.items()))
            if touch.ts >= cutoff:
                break
            self._forget(key, touch)
        while self._lists:
            request_id, listed = next(iter(self._lists.items()))
            if listed.ts >= cutoff:
                break
            del self._lists[request_id]

    def _forget(self, key: tuple[str, str], touch: _Touch) -> None:
        """Stop tracking one impression, and its (user, item) pointer if it is the latest."""
        del self._touches[key]
        latest = (touch.user, key[1])
        if self._latest.get(latest) == key:
            del self._latest[latest]

    def _trim(self) -> None:
        """Evict the oldest entries past ``max_tracked``."""
        while len(self._touches) > self._max_tracked:
            key, touch = next(iter(self._touches.items()))
            self._forget(key, touch)
            OUTCOME_EVICTIONS.labels("impression").inc()
        while len(self._lists) > self._max_tracked:
            self._lists.popitem(last=False)
            OUTCOME_EVICTIONS.labels("list").inc()


def _seconds(ts: object) -> float:
    """Epoch seconds of a datetime or an ISO 8601 string."""
    if isinstance(ts, datetime):
        return ts.timestamp()
    return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp()
