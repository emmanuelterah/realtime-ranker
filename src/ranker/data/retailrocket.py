"""Convert the RetailRocket e-commerce dataset to canonical events.

Input: ``events.csv`` with columns
``timestamp,visitorid,event,itemid,transactionid`` (timestamps in milliseconds).

RetailRocket has no impression log. With ``--with-impressions`` (the default) we
synthesize a plausible impression block around every view. That is a documented
assumption: position bias must be re-estimated if real impression logs become
available, and popularity built from this data should be treated as a proxy.

Optional: ``item_properties.csv`` (``timestamp,itemid,property,value``) is used
to build a catalog with ``categoryid``.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

EVENT_MAP = {
    "view": "view",
    "addtocart": "add_to_cart",
    "transaction": "transaction",
}


def _parse_ts(millis: str) -> datetime:
    """Convert a RetailRocket millisecond epoch string to a UTC datetime."""
    return datetime.fromtimestamp(int(millis) / 1000.0, tz=UTC)


def _iso(ts: datetime) -> str:
    """Format a UTC datetime as ISO 8601 with a ``Z`` suffix."""
    return ts.isoformat().replace("+00:00", "Z")


def read_raw(path: Path, limit: int | None = None) -> Iterator[dict[str, str]]:
    """Yield RetailRocket rows with a supported event type.

    Raises ``ValueError`` if required columns are missing. ``limit`` caps the
    number of raw rows read, counting the ones that are filtered out.
    """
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


def load_catalog(path: Path) -> dict[str, dict[str, str]]:
    """Build ``{item_id: {category_id}}`` from ``item_properties.csv``."""
    catalog: dict[str, dict[str, str]] = {}
    with path.open("r", encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            if row.get("property") == "categoryid":
                catalog[f"i_{row['itemid']}"] = {"category_id": row["value"]}
    return catalog


def convert(
    src: Path,
    *,
    with_impressions: bool = True,
    block_size: int = 9,
    seed: int = 42,
    limit: int | None = None,
) -> Iterator[dict[str, Any]]:
    """Convert RetailRocket events to canonical events.

    Two passes: the first counts item popularity so synthesized impression
    distractors are popularity-weighted; the second emits events. With
    ``with_impressions`` each view is preceded by a synthetic impression block of
    ``block_size`` items with the viewed item at a random position. Output is
    deterministic for a given ``seed``.
    """
    rng = random.Random(seed)

    # Pass 1: item popularity, used to sample plausible distractors.
    popularity: Counter[str] = Counter()
    for row in read_raw(src, limit=limit):
        popularity[row["itemid"]] += 1
    pool = list(popularity)
    pool_weights = [popularity[i] for i in pool]
    # A block cannot contain more distinct items than the catalog holds.
    effective_block = max(1, min(block_size, len(pool)))

    # Pass 2: emit canonical events.
    for idx, row in enumerate(read_raw(src, limit=limit)):
        user_id = f"u_{row['visitorid']}"
        item_id = f"i_{row['itemid']}"
        event_type = EVENT_MAP[row["event"]]
        ts = _parse_ts(row["timestamp"])
        surface = "home_feed"
        context = {"locale": "en-US"}

        if with_impressions and event_type == "view" and len(pool) > 1:
            request_id = f"req_{row['visitorid']}_{row['timestamp']}"
            position = rng.randint(1, effective_block)
            distractors: set[str] = set()
            while len(distractors) < effective_block - 1:
                cand = rng.choices(pool, weights=pool_weights, k=1)[0]
                if cand != row["itemid"]:
                    distractors.add(cand)

            slot = 0
            # Sorted: set order of strings depends on PYTHONHASHSEED, which
            # would make the output differ between runs with the same --seed.
            for cand in sorted(distractors):
                slot += 1
                if slot == position:
                    slot += 1
                yield _impression(request_id, user_id, f"i_{cand}", slot, surface, context, ts)
            yield _impression(request_id, user_id, item_id, position, surface, context, ts)

        yield {
            "schema_version": 2,
            "event_id": f"evt_rr_{idx:09d}",
            "event_type": event_type,
            "user_id": user_id,
            "item_id": item_id,
            "surface": surface,
            "context": context,
            "ts": _iso(ts),
        }


def _impression(
    request_id: str,
    user_id: str,
    item_id: str,
    position: int,
    surface: str,
    context: dict[str, str],
    ts: datetime,
) -> dict[str, Any]:
    """Build one synthetic impression event in canonical form."""
    return {
        "schema_version": 2,
        "event_id": f"evt_rr_imp_{request_id}_{position:03d}",
        "event_type": "impression",
        "request_id": request_id,
        "user_id": user_id,
        "item_id": item_id,
        "position": position,
        "surface": surface,
        "model_version": "popularity-0.1.0",
        "context": context,
        "ts": _iso(ts),
    }


def write(events: Iterator[dict[str, Any]], out: Path) -> Counter:
    """Write events as JSONL to ``out`` and return counts by event type."""
    out.parent.mkdir(parents=True, exist_ok=True)
    stats: Counter = Counter()
    with out.open("w", encoding="utf-8", newline="\n") as fh:
        for event in events:
            fh.write(json.dumps(event, separators=(",", ":")) + "\n")
            stats[event["event_type"]] += 1
    return stats


def main() -> None:
    """CLI entry point: convert RetailRocket CSVs to ``data/events.jsonl`` and a catalog."""
    parser = argparse.ArgumentParser(description="Convert RetailRocket CSV to canonical events")
    parser.add_argument("--input", type=Path, required=True, help="path to events.csv")
    parser.add_argument("--out", type=Path, default=Path("data/events.jsonl"))
    parser.add_argument("--catalog-out", type=Path, default=Path("data/catalog.json"))
    parser.add_argument("--item-properties", type=Path, default=None)
    parser.add_argument("--no-impressions", action="store_true")
    parser.add_argument("--block-size", type=int, default=9)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    if not args.input.exists():
        raise SystemExit(
            f"{args.input} not found. Download RetailRocket "
            "(Kaggle: retailrocket/ecommerce-dataset) and pass --input path/to/events.csv"
        )

    stats = write(
        convert(
            args.input,
            with_impressions=not args.no_impressions,
            block_size=args.block_size,
            seed=args.seed,
            limit=args.limit,
        ),
        args.out,
    )
    print(f"wrote {args.out}")
    for key in ("impression", "view", "add_to_cart", "transaction"):
        print(f"  {key:12s} {stats.get(key, 0)}")

    if args.item_properties and args.item_properties.exists():
        catalog = load_catalog(args.item_properties)
        args.catalog_out.parent.mkdir(parents=True, exist_ok=True)
        args.catalog_out.write_text(json.dumps(catalog, indent=2), encoding="utf-8")
        print(f"wrote {args.catalog_out} ({len(catalog)} items)")


if __name__ == "__main__":
    main()
