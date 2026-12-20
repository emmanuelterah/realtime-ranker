"""Simulated client: impressions and interactions for the lists in an API request log.

uv run python scripts/simulate_outcomes.py --serve-log logs/api.jsonl --out data/outcomes.jsonl \
    --click-rate popularity-0.1.0=0.10 --click-rate ranker-7=0.14

Each served item becomes an impression at its position. It is clicked (viewed) with
probability ``rate / log2(position + 1)``, where ``rate`` is the version's planted click
rate at position 1, and a click becomes a purchase with ``--purchase-rate``. A share
``--tag-share`` of clicks and purchases carry the ``request_id`` of their list, as a
client that tags them would send. ``--arm-effect EXPERIMENT=FACTOR`` multiplies the click
probability of users in that experiment's candidate arm, for experiments that change
parameters rather than the model version. The user id is the log's user hash. The expected list
click rate of each version, mean over lists of 1 - prod(1 - p_i), is printed so a report
can be checked against it.
"""

from __future__ import annotations

import argparse
import json
import math
import random
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ranker.data.events import impression_event, interaction_event
from ranker.offline.outcomes import recommend_records


@dataclass(frozen=True)
class Served:
    """One served list from the request log."""

    request_id: str
    user: str
    version: str
    items: list[str]
    ts: datetime
    arms: dict[str, str] = field(default_factory=dict)


@dataclass
class Planted:
    """Planted behaviour: click rate at position 1 per version, and purchase per click."""

    click_rates: dict[str, float]
    default_click_rate: float
    purchase_rate: float
    tag_share: float = 0.0
    arm_effects: dict[str, float] = field(default_factory=dict)

    def click_probability(
        self, version: str, position: int, arms: dict[str, str] | None = None
    ) -> float:
        """Probability that an impression at ``position`` (1-based) is clicked, for a user
        in ``arms``."""
        rate = self.click_rates.get(version, self.default_click_rate)
        for experiment, arm in (arms or {}).items():
            if arm == "candidate":
                rate *= self.arm_effects.get(experiment, 1.0)
        return min(1.0, rate / math.log2(position + 1))


def served_lists(paths: Iterable[Path]) -> Iterator[Served]:
    """The lists in the API's request logs, in file order."""
    for record in recommend_records(paths):
        yield Served(
            request_id=record["request_id"],
            user=record["user_hash"],
            version=record["model_version"],
            items=[str(item[0]) for item in record.get("items") or []],
            ts=datetime.fromisoformat(record["ts"]),
            arms=dict(record.get("arms") or {}),
        )


def simulate(
    lists: Iterable[Served], planted: Planted, rng: random.Random
) -> Iterator[dict[str, Any]]:
    """Impression and interaction events for ``lists``, impressions of each list first."""
    for served in lists:
        context = {"device": "sim"}
        for position, item in enumerate(served.items, start=1):
            event = impression_event(
                event_id=f"sim_imp_{served.request_id}_{position:03d}",
                request_id=served.request_id,
                user_id=served.user,
                item_id=item,
                position=position,
                surface="home_feed",
                context=context,
                ts=served.ts,
            )
            event["model_version"] = served.version
            yield event
        for position, item in enumerate(served.items, start=1):
            if rng.random() >= planted.click_probability(served.version, position, served.arms):
                continue
            clicked_at = served.ts + timedelta(seconds=rng.uniform(2, 300))
            tagged = rng.random() < planted.tag_share
            yield _interaction(served, item, "view", clicked_at, position, tagged)
            if rng.random() < planted.purchase_rate:
                bought_at = clicked_at + timedelta(seconds=rng.uniform(60, 3_600))
                yield _interaction(served, item, "transaction", bought_at, position, tagged)


def _interaction(
    served: Served, item: str, kind: str, ts: datetime, position: int, tagged: bool
) -> dict[str, Any]:
    """One view or purchase of a served item, carrying its list's id if ``tagged``."""
    event = interaction_event(
        event_id=f"sim_{kind}_{served.request_id}_{position:03d}",
        event_type=kind,
        user_id=served.user,
        item_id=item,
        surface="home_feed",
        context={"device": "sim"},
        ts=ts,
    )
    if tagged:
        event["request_id"] = served.request_id
    return event


def _click_chance(served: Served, planted: Planted) -> float:
    """The probability that at least one item of ``served`` is clicked."""
    miss = 1.0
    for position in range(1, len(served.items) + 1):
        miss *= 1.0 - planted.click_probability(served.version, position, served.arms)
    return 1.0 - miss


def expected_list_click_rates(lists: Iterable[Served], planted: Planted) -> dict[str, float]:
    """Mean over each version's lists of the probability that at least one item is clicked."""
    totals: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
    for served in lists:
        totals[served.version][0] += _click_chance(served, planted)
        totals[served.version][1] += 1.0
    return {version: hit / n for version, (hit, n) in totals.items()}


def expected_by_arm(lists: Iterable[Served], planted: Planted) -> dict[tuple[str, str], float]:
    """The same mean for each (experiment, arm) the lists were logged in."""
    totals: dict[tuple[str, str], list[float]] = defaultdict(lambda: [0.0, 0.0])
    for served in lists:
        chance = _click_chance(served, planted)
        for key in served.arms.items():
            totals[key][0] += chance
            totals[key][1] += 1.0
    return {key: hit / n for key, (hit, n) in totals.items()}


def _rate(value: str) -> tuple[str, float]:
    """Parse ``VERSION=RATE``."""
    version, _, rate = value.rpartition("=")
    if not version:
        raise argparse.ArgumentTypeError(f"expected VERSION=RATE, got {value!r}")
    return version, float(rate)


def main(argv: list[str] | None = None) -> None:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--serve-log", type=Path, nargs="+", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--click-rate", type=_rate, action="append", default=[])
    parser.add_argument("--default-click-rate", type=float, default=0.10)
    parser.add_argument("--purchase-rate", type=float, default=0.05)
    parser.add_argument("--tag-share", type=float, default=0.0)
    parser.add_argument("--arm-effect", type=_rate, action="append", default=[])
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args(argv)
    planted = Planted(
        dict(args.click_rate),
        args.default_click_rate,
        args.purchase_rate,
        args.tag_share,
        dict(args.arm_effect),
    )
    lists = list(served_lists(args.serve_log))
    events = list(simulate(lists, planted, random.Random(args.seed)))
    events.sort(key=lambda e: datetime.fromisoformat(e["ts"]))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8") as handle:
        for event in events:
            handle.write(json.dumps(event, separators=(",", ":")) + "\n")
    print(f"{len(lists)} lists -> {len(events)} events in {args.out}")
    for version, rate in sorted(expected_list_click_rates(lists, planted).items()):
        print(f"expected list click rate {version}: {rate:.4f}")
    for (experiment, arm), rate in sorted(expected_by_arm(lists, planted).items()):
        print(f"expected list click rate {experiment} {arm}: {rate:.4f}")


if __name__ == "__main__":
    main()
