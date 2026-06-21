"""Build the popularity artifact from canonical events.

Two passes: one to find the newest event (the decay reference point), one to
accumulate time-decayed, weighted positive interactions.

    weight = positive_weight(event_type) * 0.5 ** (age_days / half_life_days)

Impressions are deliberately excluded: they are exposure, not preference.

``build_from_events`` is the point-in-time core shared with offline
evaluation: given an ``as_of`` instant it decays relative to that instant and
refuses any event at or after it, so an evaluation can never fit popularity on
the future it is scoring.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ranker.common.schemas import POSITIVE_WEIGHTS, EventType

TOP_N = 500


def iter_events(path: Path) -> Iterator[dict[str, Any]]:
    """Yield each non-blank line of a JSONL file as a dict."""
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                yield json.loads(line)


def _ts(value: str | datetime) -> datetime:
    """Parse an ISO 8601 string (or pass through a datetime) as an aware UTC datetime."""
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


class LeakageError(ValueError):
    """An event at or after the as-of instant reached a point-in-time fit."""


def _table(counts: Counter[str], top_n: int) -> list[dict[str, Any]]:
    """Top ``top_n`` items by count, with scores normalised so the leader scores 1.0."""
    if not counts:
        return []
    ranked = counts.most_common(top_n)
    top = ranked[0][1] or 1.0
    return [{"item_id": item_id, "score": round(value / top, 6)} for item_id, value in ranked]


def build(
    events_path: Path,
    *,
    half_life_days: float = 7.0,
    top_n: int = TOP_N,
    version: str | None = None,
) -> dict[str, Any]:
    """Build the serving popularity artifact from a JSONL events file.

    Two passes over the file: the first finds the newest event, which becomes the
    decay reference; the second delegates to ``build_from_events``.
    """
    if not events_path.exists():
        raise SystemExit(f"{events_path} not found. Run `make data` first.")

    newest: datetime | None = None
    event_count = 0
    for event in iter_events(events_path):
        event_count += 1
        ts = _ts(event["ts"])
        if newest is None or ts > newest:
            newest = ts

    if newest is None:
        raise SystemExit(f"{events_path} contains no events")

    # The newest event is the reference point; it is included (inclusive as-of).
    artifact = build_from_events(
        iter_events(events_path),
        as_of=newest,
        inclusive=True,
        half_life_days=half_life_days,
        top_n=top_n,
        version=version,
    )
    artifact["meta"]["event_count"] = event_count
    return artifact


def build_from_events(
    events: Iterable[dict[str, Any]],
    *,
    as_of: datetime,
    inclusive: bool = False,
    half_life_days: float = 7.0,
    top_n: int = TOP_N,
    version: str | None = None,
    built_at: datetime | None = None,
) -> dict[str, Any]:
    """Popularity as known at ``as_of``.

    Events must be strictly before ``as_of`` (or at it, with ``inclusive``);
    anything later raises ``LeakageError`` rather than being silently dropped,
    because a caller that passes future events has a bug worth knowing about.
    """
    as_of = _ts(as_of)
    newest = as_of
    event_count = 0
    global_counts: Counter[str] = Counter()
    by_surface: dict[str, Counter[str]] = defaultdict(Counter)
    by_locale: dict[str, Counter[str]] = defaultdict(Counter)
    by_surface_locale: dict[str, Counter[str]] = defaultdict(Counter)
    positives = 0

    for event in events:
        event_count += 1
        event_ts = _ts(event["ts"])
        if event_ts > as_of or (event_ts == as_of and not inclusive):
            raise LeakageError(
                f"event {event.get('event_id', '?')} at {event_ts.isoformat()} "
                f"is not before as_of {as_of.isoformat()}"
            )
        try:
            event_type = EventType(event["event_type"])
        except ValueError:
            continue
        weight = POSITIVE_WEIGHTS.get(event_type)
        if weight is None:
            continue

        age_days = max(0.0, (newest - event_ts).total_seconds() / 86_400.0)
        value = weight * (0.5 ** (age_days / half_life_days))
        item_id = event["item_id"]
        positives += 1

        global_counts[item_id] += value

        context = event.get("context") or {}
        surface = event.get("surface") or context.get("surface")
        locale = context.get("locale")

        if surface:
            by_surface[surface][item_id] += value
        if locale:
            by_locale[locale][item_id] += value
        if surface and locale:
            by_surface_locale[f"{surface}|{locale}"][item_id] += value

    artifact = {
        "version": version or f"popularity-{newest:%Y%m%d}",
        "built_at": (built_at or datetime.now(UTC)).isoformat().replace("+00:00", "Z"),
        "half_life_days": half_life_days,
        "global": _table(global_counts, top_n),
        "by_surface": {key: _table(counts, top_n) for key, counts in by_surface.items()},
        "by_locale": {key: _table(counts, top_n) for key, counts in by_locale.items()},
        "by_surface_locale": {
            key: _table(counts, top_n) for key, counts in by_surface_locale.items()
        },
        "meta": {
            "event_count": event_count,
            "positive_events": positives,
            "items": len(global_counts),
            "as_of": newest.isoformat().replace("+00:00", "Z"),
        },
    }
    return artifact


def main() -> None:
    """CLI entry point: build ``artifacts/popularity.json`` from an events file."""
    parser = argparse.ArgumentParser(description="Build popularity artifact")
    parser.add_argument("--events", type=Path, default=Path("data/events.jsonl"))
    parser.add_argument("--out", type=Path, default=Path("artifacts/popularity.json"))
    parser.add_argument("--half-life-days", type=float, default=7.0)
    parser.add_argument("--top-n", type=int, default=TOP_N)
    parser.add_argument("--version", default=None)
    args = parser.parse_args()

    artifact = build(
        args.events,
        half_life_days=args.half_life_days,
        top_n=args.top_n,
        version=args.version,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(artifact, indent=2), encoding="utf-8")

    meta = artifact["meta"]
    print(f"wrote {args.out}")
    print(f"  version      {artifact['version']}")
    print(f"  events       {meta['event_count']}")
    print(f"  positives    {meta['positive_events']}")
    print(f"  items        {meta['items']}")
    print(f"  surfaces     {len(artifact['by_surface'])}")
    print(f"  locales      {len(artifact['by_locale'])}")


if __name__ == "__main__":
    main()
