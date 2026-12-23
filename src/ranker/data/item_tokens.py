"""Property tokens for the two-tower item tower, from RetailRocket's ``item_properties``.

    python -m ranker.data.item_tokens --catalog data/retailrocket/catalog.json \\
        --item-properties data/retailrocket/raw/item_properties_part1.csv \\
        data/retailrocket/raw/item_properties_part2.csv \\
        --out data/retailrocket/item_tokens.json

RetailRocket hashes every property value except the category and availability, but a
hashed value shared by several items still says they have something in common. Each
catalog item gets the earliest value of each property, as the catalog does for the
category; each space-separated part of a value becomes a token ``<property>:<part>``.
Tokens on fewer than ``--min-items`` items or more than ``--max-share`` of them are
dropped, and an item keeps at most ``--cap``, rarest first.
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from collections.abc import Iterable
from pathlib import Path

SKIPPED = frozenset({"categoryid", "available"})


def earliest_values(paths: Iterable[Path], items: set[str]) -> dict[str, dict[str, str]]:
    """``{item_id: {property: value}}``: each property's earliest value per item in
    ``items``, ties broken by value."""
    first: dict[tuple[str, str], tuple[int, str]] = {}
    for path in paths:
        with path.open("r", encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                item, prop = f"i_{row['itemid']}", row["property"]
                if item not in items or prop in SKIPPED:
                    continue
                key, seen = (item, prop), (int(row["timestamp"]), row["value"])
                if key not in first or seen < first[key]:
                    first[key] = seen
    out: dict[str, dict[str, str]] = {}
    for (item, prop), (_, value) in sorted(first.items()):
        out.setdefault(item, {})[prop] = value
    return out


def property_tokens(
    values: dict[str, dict[str, str]], *, min_items: int, max_share: float, cap: int
) -> dict[str, list[str]]:
    """Each item's tokens that appear on at least ``min_items`` items and at most
    ``max_share`` of them, rarest first, at most ``cap``."""
    tokens = {
        item: {f"{prop}:{part}" for prop, value in props.items() for part in value.split()}
        for item, props in values.items()
    }
    counts: Counter[str] = Counter(t for ts in tokens.values() for t in ts)
    limit = max_share * len(tokens)
    out = {}
    for item, ts in sorted(tokens.items()):
        kept = sorted((counts[t], t) for t in ts if min_items <= counts[t] <= limit)
        out[item] = [t for _, t in kept[:cap]]
    return out


def main() -> None:
    """CLI: write the property tokens of every catalog item as JSON."""
    parser = argparse.ArgumentParser(description="Item property tokens for the item tower")
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--item-properties", type=Path, nargs="+", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--min-items", type=int, default=5)
    parser.add_argument("--max-share", type=float, default=0.5)
    parser.add_argument("--cap", type=int, default=64)
    args = parser.parse_args()
    items = set(json.loads(args.catalog.read_text(encoding="utf-8")))
    values = earliest_values(args.item_properties, items)
    tokens = property_tokens(
        values, min_items=args.min_items, max_share=args.max_share, cap=args.cap
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(tokens, sort_keys=True), encoding="utf-8")
    kept = {t for ts in tokens.values() for t in ts}
    sizes = sorted(len(ts) for ts in tokens.values())
    median = sizes[len(sizes) // 2] if sizes else 0
    print(
        f"wrote {args.out}: {len(tokens)} of {len(items)} items, "
        f"{len(kept)} tokens, median {median} per item"
    )


if __name__ == "__main__":
    main()
