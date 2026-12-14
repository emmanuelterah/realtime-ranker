"""Convert the RetailRocket dataset to canonical events.

RetailRocket has no impression log; ``convert`` can synthesize one around each view.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple

from ranker.data.events import distractor_slots, impression_event, interaction_event

EVENT_MAP = {
    "view": "view",
    "addtocart": "add_to_cart",
    "transaction": "transaction",
}
EVENT_ORDER = {"view": 0, "addtocart": 1, "transaction": 2}


class Row(NamedTuple):
    """One raw RetailRocket event with integer ids."""

    ts_ms: int
    visitor: int
    event: str
    item: int


@dataclass(frozen=True)
class SubsetConfig:
    """Which raw events enter the converted subset.

    Repeat views are views of the item the visitor's previous event was on.
    Visitors above ``max_user_events`` are dropped before the k-core filter,
    which then keeps visitors with at least ``min_user_events`` events and
    items with at least ``min_item_events`` events until both hold together.
    """

    collapse_repeat_views: bool = True
    max_user_events: int = 1000
    min_user_events: int = 5
    min_item_events: int = 20


def _parse_ts(millis: int) -> datetime:
    """Convert a RetailRocket millisecond epoch to a UTC datetime."""
    return datetime.fromtimestamp(millis / 1000.0, tz=UTC)


def read_raw(path: Path, limit: int | None = None) -> Iterator[dict[str, str]]:
    """Yield rows with a supported event type. ``limit`` caps raw rows read."""
    with path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        required = {"timestamp", "visitorid", "event", "itemid"}
        missing = required - set(reader.fieldnames or ())
        if missing:
            raise ValueError(f"{path} is missing columns: {sorted(missing)}")
        for idx, row in enumerate(reader):
            if limit is not None and idx >= limit:
                return
            if row["event"] not in EVENT_MAP:
                continue
            yield row


def load_rows(path: Path, limit: int | None = None) -> list[Row]:
    """Supported events from ``path``, sorted by time, visitor, event type and item."""
    rows = [
        Row(int(r["timestamp"]), int(r["visitorid"]), r["event"], int(r["itemid"]))
        for r in read_raw(path, limit=limit)
    ]
    rows.sort(key=lambda r: (r.ts_ms, r.visitor, EVENT_ORDER[r.event], r.item))
    return rows


def collapse_repeat_views(rows: Iterable[Row]) -> list[Row]:
    """Drop each view whose item equals the visitor's previous event's item."""
    last: dict[int, int] = {}
    out = []
    for row in rows:
        if not (row.event == "view" and last.get(row.visitor) == row.item):
            out.append(row)
        last[row.visitor] = row.item
    return out


def k_core(rows: list[Row], min_user: int, min_item: int, max_user: int) -> list[Row]:
    """Rows of visitors within ``max_user`` events, then the (``min_user``, ``min_item``) core."""
    totals = Counter(r.visitor for r in rows)
    rows = [r for r in rows if totals[r.visitor] <= max_user]
    while True:
        users = Counter(r.visitor for r in rows)
        items = Counter(r.item for r in rows)
        kept = [r for r in rows if users[r.visitor] >= min_user and items[r.item] >= min_item]
        if len(kept) == len(rows):
            return kept
        rows = kept


def select_subset(rows: list[Row], cfg: SubsetConfig) -> list[Row]:
    """Apply ``cfg`` to time-sorted ``rows``."""
    if cfg.collapse_repeat_views:
        rows = collapse_repeat_views(rows)
    return k_core(rows, cfg.min_user_events, cfg.min_item_events, cfg.max_user_events)


class _DistractorSampler:
    """Draws slate distractors in proportion to item popularity before each view."""

    def __init__(self, catalog: Sequence[int], seed: int) -> None:
        """Sample from ``catalog`` uniformly until enough items have been seen."""
        self._rng = random.Random(seed)
        self._catalog = sorted(set(catalog))
        self._past: list[int] = []
        self._distinct: set[int] = set()

    def observe(self, item: int) -> None:
        """Count one event on ``item``."""
        self._past.append(item)
        self._distinct.add(item)

    def position(self, block: int) -> int:
        """The target's slot in a block of ``block``."""
        return self._rng.randint(1, block)

    def draw(self, target: int, count: int) -> list[int]:
        """``count`` distinct items other than ``target``, sorted."""
        enough = len(self._distinct - {target}) >= count
        out: set[int] = set()
        while len(out) < count:
            cand = self._rng.choice(self._past) if enough else self._rng.choice(self._catalog)
            if cand != target:
                out.add(cand)
        return sorted(out)


def to_events(
    rows: list[Row], *, with_impressions: bool = True, block_size: int = 9, seed: int = 42
) -> Iterator[dict[str, Any]]:
    """Canonical events for time-sorted ``rows``, with an impression block before each view."""
    sampler = _DistractorSampler([r.item for r in rows], seed)
    distinct_items = len({r.item for r in rows})
    block = max(1, min(block_size, distinct_items))
    surface = "home_feed"
    context = {"locale": "en-US"}

    for idx, row in enumerate(rows):
        user_id = f"u_{row.visitor}"
        item_id = f"i_{row.item}"
        ts = _parse_ts(row.ts_ms)

        if with_impressions and row.event == "view" and distinct_items > 1:
            request_id = f"req_rr_{idx:09d}"
            position = sampler.position(block)
            distractors = sampler.draw(row.item, block - 1)
            shown = [(f"i_{c}", slot) for c, slot in distractor_slots(distractors, position)]
            for shown_id, slot in [*shown, (item_id, position)]:
                yield impression_event(
                    event_id=f"evt_rr_imp_{request_id}_{slot:03d}",
                    request_id=request_id,
                    user_id=user_id,
                    item_id=shown_id,
                    position=slot,
                    surface=surface,
                    context=context,
                    ts=ts,
                )

        yield interaction_event(
            event_id=f"evt_rr_{idx:09d}",
            event_type=EVENT_MAP[row.event],
            user_id=user_id,
            item_id=item_id,
            surface=surface,
            context=context,
            ts=ts,
        )
        sampler.observe(row.item)


def convert(
    src: Path,
    *,
    with_impressions: bool = True,
    block_size: int = 9,
    seed: int = 42,
    limit: int | None = None,
    subset: SubsetConfig | None = None,
) -> Iterator[dict[str, Any]]:
    """Yield canonical events in time order, optionally filtered by ``subset``."""
    rows = load_rows(src, limit=limit)
    if subset is not None:
        rows = select_subset(rows, subset)
    yield from to_events(rows, with_impressions=with_impressions, block_size=block_size, seed=seed)


def load_catalog(*paths: Path) -> dict[str, dict[str, str]]:
    """``{item_id: {category_id}}`` from ``item_properties`` files, earliest value per item."""
    first: dict[str, tuple[int, str]] = {}
    for path in paths:
        with path.open("r", encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                if row.get("property") != "categoryid":
                    continue
                item, ts = f"i_{row['itemid']}", int(row["timestamp"])
                if item not in first or (ts, row["value"]) < first[item]:
                    first[item] = (ts, row["value"])
    return {item: {"category_id": value} for item, (_, value) in sorted(first.items())}


def subset_catalog(
    items: Iterable[str], categories: dict[str, dict[str, str]]
) -> dict[str, dict[str, str]]:
    """A catalog entry for every item in ``items``, with its category where known."""
    return {item: dict(categories.get(item, {})) for item in sorted(set(items))}


def write(events: Iterator[dict[str, Any]], out: Path) -> tuple[Counter, set[str]]:
    """Write events as JSONL to ``out``; return counts by event type and the item ids seen."""
    out.parent.mkdir(parents=True, exist_ok=True)
    stats: Counter = Counter()
    items: set[str] = set()
    users: dict[str, int] = defaultdict(int)
    with out.open("w", encoding="utf-8", newline="\n") as fh:
        for event in events:
            fh.write(json.dumps(event, separators=(",", ":")) + "\n")
            stats[event["event_type"]] += 1
            items.add(event["item_id"])
            users[event["user_id"]] += 1
    stats["users"] = len(users)
    return stats, items


def main() -> None:
    """CLI: convert RetailRocket CSVs to canonical events and a catalog."""
    parser = argparse.ArgumentParser(description="Convert RetailRocket CSV to canonical events")
    parser.add_argument("--input", type=Path, required=True, help="path to events.csv")
    parser.add_argument("--out", type=Path, default=Path("data/events.jsonl"))
    parser.add_argument("--catalog-out", type=Path, default=Path("data/catalog.json"))
    parser.add_argument(
        "--item-properties", type=Path, nargs="*", default=[], help="item_properties CSV files"
    )
    parser.add_argument("--no-impressions", action="store_true")
    parser.add_argument("--block-size", type=int, default=9)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--full", action="store_true", help="convert every event, unfiltered")
    defaults = SubsetConfig()
    parser.add_argument("--max-user-events", type=int, default=defaults.max_user_events)
    parser.add_argument("--min-user-events", type=int, default=defaults.min_user_events)
    parser.add_argument("--min-item-events", type=int, default=defaults.min_item_events)
    parser.add_argument("--keep-repeat-views", action="store_true")
    args = parser.parse_args()

    if not args.input.exists():
        raise SystemExit(
            f"{args.input} not found. Download RetailRocket "
            "(Kaggle: retailrocket/ecommerce-dataset) and pass --input path/to/events.csv"
        )

    subset = (
        None
        if args.full
        else SubsetConfig(
            collapse_repeat_views=not args.keep_repeat_views,
            max_user_events=args.max_user_events,
            min_user_events=args.min_user_events,
            min_item_events=args.min_item_events,
        )
    )
    stats, items = write(
        convert(
            args.input,
            with_impressions=not args.no_impressions,
            block_size=args.block_size,
            seed=args.seed,
            limit=args.limit,
            subset=subset,
        ),
        args.out,
    )
    print(f"wrote {args.out} ({stats['users']} users, {len(items)} items)")
    for key in ("impression", "view", "add_to_cart", "transaction"):
        print(f"  {key:12s} {stats.get(key, 0)}")

    missing = [p for p in args.item_properties if not p.exists()]
    if missing:
        raise SystemExit(f"item properties not found: {', '.join(map(str, missing))}")
    catalog = subset_catalog(items, load_catalog(*args.item_properties))
    args.catalog_out.parent.mkdir(parents=True, exist_ok=True)
    args.catalog_out.write_text(json.dumps(catalog, indent=2, sort_keys=True), encoding="utf-8")
    with_category = sum(1 for v in catalog.values() if v)
    print(f"wrote {args.catalog_out} ({len(catalog)} items, {with_category} with a category)")


if __name__ == "__main__":
    main()
