"""Build the popularity artifact from canonical events.

Two passes: one to find the newest event (the decay reference point), one to
accumulate time-decayed, weighted positive interactions.

    weight = positive_weight(event_type) * 0.5 ** (age_days / half_life_days)

Impressions are deliberately excluded: they are exposure, not preference.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ranker.common.schemas import POSITIVE_WEIGHTS, EventType

TOP_N = 500


def iter_events(path: Path) -> Iterator[dict[str, Any]]:
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                yield json.loads(line)


def _ts(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _table(counts: Counter[str], top_n: int) -> list[dict[str, Any]]:
    if not counts:
        return []
    ranked = counts.most_common(top_n)
    top = ranked[0][1] or 1.0
    return [
        {"item_id": item_id, "score": round(value / top, 6)} for item_id, value in ranked
    ]


def build(
    events_path: Path,
    *,
    half_life_days: float = 7.0,
    top_n: int = TOP_N,
    version: str | None = None,
) -> dict[str, Any]:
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

    global_counts: Counter[str] = Counter()
    by_surface: dict[str, Counter[str]] = defaultdict(Counter)
    by_locale: dict[str, Counter[str]] = defaultdict(Counter)
    by_surface_locale: dict[str, Counter[str]] = defaultdict(Counter)
    positives = 0

    for event in iter_events(events_path):
        try:
            event_type = EventType(event["event_type"])
        except ValueError:
            continue
        weight = POSITIVE_WEIGHTS.get(event_type)
        if weight is None:
            continue

        age_days = max(0.0, (newest - _ts(event["ts"])).total_seconds() / 86_400.0)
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
        "built_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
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
            "newest_event_ts": newest.isoformat().replace("+00:00", "Z"),
        },
    }
    return artifact


def main() -> None:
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
