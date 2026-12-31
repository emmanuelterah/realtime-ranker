"""Deterministic synthetic events for local runs and tests."""

from __future__ import annotations

import argparse
import json
import random
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from ranker.data.events import distractor_slots, impression_event, interaction_event

SURFACES = ("home_feed", "search", "item_page")
LOCALES = ("en-US", "en-GB", "de-DE")
DEVICES = ("mobile", "desktop", "tablet")
CATEGORIES = 20
DEFAULT_END = datetime(2026, 5, 31, tzinfo=UTC)


def _zipf_weights(n: int, exponent: float = 1.15) -> list[float]:
    """Zipf weights ``1 / rank**exponent`` for ``n`` items, most popular first."""
    return [1.0 / ((i + 1) ** exponent) for i in range(n)]


@dataclass(frozen=True)
class _Catalog:
    """Item ids, Zipf weights, and item indexes per category."""

    item_ids: list[str]
    weights: list[float]
    by_category: dict[int, list[int]]

    @classmethod
    def build(cls, items: int) -> _Catalog:
        """Catalog of ``items`` items spread round-robin over the categories."""
        by_category: dict[int, list[int]] = {}
        for idx in range(items):
            by_category.setdefault(idx % CATEGORIES, []).append(idx)
        return cls([f"i_{idx:06d}" for idx in range(items)], _zipf_weights(items), by_category)


@dataclass(frozen=True)
class _User:
    """A synthetic user's fixed attributes."""

    index: int
    affinity: int
    surface: str
    context: dict[str, str]

    @property
    def user_id(self) -> str:
        """Canonical user id."""
        return f"u_{self.index:06d}"


def _request_events(
    rng: random.Random, catalog: _Catalog, user: _User, seq: int, ts: datetime
) -> Iterator[dict[str, Any]]:
    """One request: an impression slate, a view of the target, maybe a cart and a purchase."""
    items = len(catalog.item_ids)
    request_id = f"req_{user.index:06d}_{seq:04d}"
    if rng.random() < 0.70:
        pool = catalog.by_category[user.affinity]
        target = rng.choices(pool, weights=[catalog.weights[i] for i in pool], k=1)[0]
    else:
        target = rng.choices(range(items), weights=catalog.weights, k=1)[0]
    target_id = catalog.item_ids[target]

    block = min(rng.randint(8, 12), items)
    position = rng.randint(1, block)
    distractors: set[int] = set()
    while len(distractors) < block - 1:
        cand = rng.choices(range(items), weights=catalog.weights, k=1)[0]
        if cand != target:
            distractors.add(cand)

    shown = [(catalog.item_ids[c], slot) for c, slot in distractor_slots(distractors, position)]
    for item_id, slot in [*shown, (target_id, position)]:
        yield impression_event(
            event_id=f"evt_imp_{request_id}_{slot:03d}",
            request_id=request_id,
            user_id=user.user_id,
            item_id=item_id,
            position=slot,
            surface=user.surface,
            context=dict(user.context),
            ts=ts,
        )

    def outcome(kind: str, suffix: str, at: datetime) -> dict[str, Any]:
        """An interaction with the target item."""
        return interaction_event(
            event_id=f"evt_{user.index:06d}_{seq:04d}_{suffix}",
            event_type=kind,
            user_id=user.user_id,
            item_id=target_id,
            surface=user.surface,
            context=dict(user.context),
            ts=at,
        )

    view_ts = ts + timedelta(seconds=rng.uniform(2, 30))
    yield outcome("view", "view", view_ts)
    if rng.random() < 0.08:
        yield outcome("add_to_cart", "cart", view_ts + timedelta(seconds=rng.uniform(5, 120)))
    if rng.random() < 0.03:
        yield outcome("transaction", "txn", view_ts + timedelta(seconds=rng.uniform(60, 3_600)))


def generate(
    *,
    users: int = 500,
    items: int = 400,
    days: int = 30,
    events_per_user: int = 12,
    seed: int = 42,
    end: datetime = DEFAULT_END,
) -> Iterator[dict[str, Any]]:
    """Yield impressions, views, add-to-carts and transactions ending at ``end``."""
    rng = random.Random(seed)
    end = (end if end.tzinfo else end.replace(tzinfo=UTC)).astimezone(UTC).replace(microsecond=0)
    start = end - timedelta(days=days)
    catalog = _Catalog.build(items)

    for user_idx in range(users):
        affinity = rng.randrange(CATEGORIES)
        device = rng.choice(DEVICES)
        surface = rng.choice(SURFACES)
        locale = rng.choice(LOCALES)
        user = _User(user_idx, affinity, surface, {"locale": locale, "device": device})

        n_events = max(1, int(rng.gauss(events_per_user, events_per_user * 0.3)))
        offsets = sorted(rng.uniform(0, days * 86_400) for _ in range(n_events))
        for seq, offset in enumerate(offsets):
            yield from _request_events(rng, catalog, user, seq, start + timedelta(seconds=offset))


def catalog_for(items: int) -> dict[str, dict[str, int]]:
    """The item metadata matching ``generate(..., items=items)``."""
    return {f"i_{idx:06d}": {"category_id": idx % CATEGORIES} for idx in range(items)}


def write_catalog(items: int, path: Path) -> None:
    """Write the synthetic item catalog to ``path``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(catalog_for(items), indent=2), encoding="utf-8")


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
    """CLI: write synthetic events and catalog."""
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

    write_catalog(args.items, args.catalog_out)

    print(f"wrote {args.out}")
    for key in ("impression", "view", "add_to_cart", "transaction", "users", "items"):
        print(f"  {key:12s} {stats.get(key, 0)}")


if __name__ == "__main__":
    main()
