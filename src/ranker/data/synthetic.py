"""Synthetic event generator.

Exists so the whole pipeline is runnable before the real dataset is downloaded,
and so tests have a deterministic fixture. It intentionally reproduces the
properties that matter later: Zipf popularity, per-user category affinity,
position bias, and delayed conversion events.

Not a substitute for real data. Every metric produced from this is a smoke test.

The time window ends at a fixed instant (``--end``) rather than "now", so the
same arguments produce byte-identical output on any day. Reproducible P1
baselines depend on that.
"""

from __future__ import annotations

import argparse
import json
import random
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

SURFACES = ("home_feed", "search", "item_page")
LOCALES = ("en-US", "en-GB", "de-DE")
DEVICES = ("mobile", "desktop", "tablet")
CATEGORIES = 20
DEFAULT_END = datetime(2026, 5, 31, tzinfo=UTC)


def _zipf_weights(n: int, exponent: float = 1.15) -> list[float]:
    """Zipf weights ``1 / rank**exponent`` for ``n`` items, most popular first."""
    return [1.0 / ((i + 1) ** exponent) for i in range(n)]


def _iso(ts: datetime) -> str:
    """Format a datetime in UTC as ISO 8601 with a ``Z`` suffix."""
    return ts.astimezone(UTC).isoformat().replace("+00:00", "Z")


def generate(
    *,
    users: int = 500,
    items: int = 400,
    days: int = 30,
    events_per_user: int = 12,
    seed: int = 42,
    end: datetime = DEFAULT_END,
) -> Iterator[dict[str, Any]]:
    """Yield a deterministic synthetic event stream.

    Each user gets a home category, surface, locale and device. Every request
    produces an impression block with one target item (70% from the user's
    category, Zipf-weighted), a view of the target, and occasional add-to-cart and
    transaction events with realistic delays. The window ends at ``end``, so the
    same arguments always produce the same events.
    """
    rng = random.Random(seed)
    end = (end if end.tzinfo else end.replace(tzinfo=UTC)).astimezone(UTC)
    end = end.replace(microsecond=0)
    start = end - timedelta(days=days)

    item_ids = [f"i_{idx:06d}" for idx in range(items)]
    weights = _zipf_weights(items)
    by_category: dict[int, list[int]] = {}
    for idx in range(items):
        by_category.setdefault(idx % CATEGORIES, []).append(idx)

    for user_idx in range(users):
        user_id = f"u_{user_idx:06d}"
        affinity = rng.randrange(CATEGORIES)
        device = rng.choice(DEVICES)
        surface = rng.choice(SURFACES)
        locale = rng.choice(LOCALES)

        n_events = max(1, int(rng.gauss(events_per_user, events_per_user * 0.3)))
        offsets = sorted(rng.uniform(0, days * 86_400) for _ in range(n_events))

        for seq, offset in enumerate(offsets):
            ts = start + timedelta(seconds=offset)
            request_id = f"req_{user_idx:06d}_{seq:04d}"

            # 70% of picks come from the user's affinity category.
            if rng.random() < 0.70:
                pool = by_category[affinity]
                target = rng.choices(pool, weights=[weights[i] for i in pool], k=1)[0]
            else:
                target = rng.choices(range(items), weights=weights, k=1)[0]
            target_id = item_ids[target]

            block = min(rng.randint(8, 12), items)
            position = rng.randint(1, block)
            distractors: set[int] = set()
            while len(distractors) < block - 1:
                cand = rng.choices(range(items), weights=weights, k=1)[0]
                if cand != target:
                    distractors.add(cand)

            slot = 0
            for cand in distractors:
                slot += 1
                if slot == position:
                    slot += 1
                yield _impression(
                    request_id, user_id, item_ids[cand], slot, surface, locale, device, ts
                )
            yield _impression(request_id, user_id, target_id, position, surface, locale, device, ts)

            view_ts = ts + timedelta(seconds=rng.uniform(2, 30))
            yield _interaction(
                f"evt_{user_idx:06d}_{seq:04d}_view",
                "view",
                user_id,
                target_id,
                surface,
                locale,
                device,
                view_ts,
            )

            if rng.random() < 0.08:
                yield _interaction(
                    f"evt_{user_idx:06d}_{seq:04d}_cart",
                    "add_to_cart",
                    user_id,
                    target_id,
                    surface,
                    locale,
                    device,
                    view_ts + timedelta(seconds=rng.uniform(5, 120)),
                )
            if rng.random() < 0.03:
                yield _interaction(
                    f"evt_{user_idx:06d}_{seq:04d}_txn",
                    "transaction",
                    user_id,
                    target_id,
                    surface,
                    locale,
                    device,
                    view_ts + timedelta(seconds=rng.uniform(60, 3_600)),
                )


def _impression(
    request_id: str,
    user_id: str,
    item_id: str,
    position: int,
    surface: str,
    locale: str,
    device: str,
    ts: datetime,
) -> dict[str, Any]:
    """Build one impression event in canonical form."""
    return {
        "schema_version": 2,
        "event_id": f"evt_imp_{request_id}_{position:03d}",
        "event_type": "impression",
        "request_id": request_id,
        "user_id": user_id,
        "item_id": item_id,
        "position": position,
        "surface": surface,
        "model_version": "popularity-0.1.0",
        "context": {"locale": locale, "device": device},
        "ts": _iso(ts),
    }


def _interaction(
    event_id: str,
    event_type: str,
    user_id: str,
    item_id: str,
    surface: str,
    locale: str,
    device: str,
    ts: datetime,
) -> dict[str, Any]:
    """Build one view, add-to-cart or transaction event in canonical form."""
    return {
        "schema_version": 2,
        "event_id": event_id,
        "event_type": event_type,
        "user_id": user_id,
        "item_id": item_id,
        "surface": surface,
        "context": {"locale": locale, "device": device},
        "ts": _iso(ts),
    }


def write_jsonl(events: Iterator[dict[str, Any]], out: Path) -> Counter:
    """Write events as JSONL to ``out`` and return counts by type plus user and item totals."""
    out.parent.mkdir(parents=True, exist_ok=True)
    stats: Counter = Counter()
    users: set[str] = set()
    items: set[str] = set()
    with out.open("w", encoding="utf-8", newline="\n") as fh:
        for event in events:
            fh.write(json.dumps(event, separators=(",", ":")) + "\n")
            stats[event["event_type"]] += 1
            users.add(event["user_id"])
            items.add(event["item_id"])
    stats["users"] = len(users)
    stats["items"] = len(items)
    return stats


def main() -> None:
    """CLI entry point: write synthetic ``data/events.jsonl`` and ``data/catalog.json``."""
    parser = argparse.ArgumentParser(description="Generate synthetic ranking events")
    parser.add_argument("--users", type=int, default=500)
    parser.add_argument("--items", type=int, default=400)
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--events-per-user", type=int, default=12)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--end",
        type=datetime.fromisoformat,
        default=DEFAULT_END,
        help="end of the event window (ISO 8601); fixed by default for reproducibility",
    )
    parser.add_argument("--out", type=Path, default=Path("data/events.jsonl"))
    parser.add_argument("--catalog-out", type=Path, default=Path("data/catalog.json"))
    args = parser.parse_args()

    stats = write_jsonl(
        generate(
            users=args.users,
            items=args.items,
            days=args.days,
            events_per_user=args.events_per_user,
            seed=args.seed,
            end=args.end,
        ),
        args.out,
    )

    catalog = {f"i_{idx:06d}": {"category_id": idx % CATEGORIES} for idx in range(args.items)}
    args.catalog_out.parent.mkdir(parents=True, exist_ok=True)
    args.catalog_out.write_text(json.dumps(catalog, indent=2), encoding="utf-8")

    print(f"wrote {args.out}")
    for key in ("impression", "view", "add_to_cart", "transaction", "users", "items"):
        print(f"  {key:12s} {stats.get(key, 0)}")


if __name__ == "__main__":
    main()
