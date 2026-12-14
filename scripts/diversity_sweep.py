"""Validation NDCG@10 and category diversity of a ranker's order, by category decay.

    python scripts/diversity_sweep.py --config configs/retailrocket/ranking.yaml --source als

The ranker is fitted once before the validation split and scores each validation
request once; every decay re-orders those same scores. The test split is never
read. Selection rule, fixed before any result: the smallest decay whose
validation NDCG@10 is at least ``1 - budget`` times the undiversified ranker's.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ranker.data.catalog import load_categories
from ranker.offline.snapshot import resolve_snapshot, verify_snapshot
from ranker.ranking.diversity import diversify
from ranker.training.baselines import PopularityModel
from ranker.training.config import EvalConfig, add_override_argument, parse_assignments
from ranker.training.dataset import EvalRequest, build_dataset
from ranker.training.metrics import category_entropy, ndcg_at_k, paired_lift_ci, recall_at_k
from ranker.training.ranker import CANDIDATE_SOURCES, RankerModel

DECAYS = (1.0, 0.95, 0.9, 0.85, 0.8, 0.7, 0.6, 0.5, 0.4, 0.3)
K = 10
Ranked = tuple[list[str], list[float] | None]


@dataclass
class Point:
    """Per-request metrics at one decay, and the items shown across requests."""

    ndcg: list[float] = field(default_factory=list)
    recall: list[float] = field(default_factory=list)
    entropy: list[float] = field(default_factory=list)
    shown: set[str] = field(default_factory=set)


def mean(values: list[float]) -> float:
    """Arithmetic mean; 0.0 for an empty list."""
    return sum(values) / len(values) if values else 0.0


def sweep(
    lists: list[Ranked],
    gains: list[dict[str, int]],
    categories: dict[str, str],
    decays: tuple[float, ...],
) -> dict[float, Point]:
    """Metrics for each decay. ``lists`` holds each request's ranked items with calibrated
    probabilities, or ``None`` probabilities for a fallback list that is not diversified."""
    out: dict[float, Point] = {}
    for decay in decays:
        point = Point()
        for (items, probs), g in zip(lists, gains, strict=True):
            if probs is None:
                top = items[:K]
            else:
                top = [items[i] for i in diversify(items, probs, categories, decay, K)[:K]]
            point.ndcg.append(ndcg_at_k(top, g, K))
            point.recall.append(recall_at_k(top, g, K))
            point.entropy.append(category_entropy(top, categories))
            point.shown.update(top)
        out[decay] = point
    return out


def ranked_lists(model: RankerModel, requests: list[EvalRequest]) -> list[Ranked]:
    """Each request's candidates in ranker order with calibrated probabilities."""
    lists: list[Ranked] = []
    for req in requests:
        scored = model.scored(req)
        if scored is None:
            lists.append((model.rank(req, K), None))
        else:
            lists.append(([i for i, _, _ in scored], [p for _, _, p in scored]))
    return lists


def summarise(
    results: dict[float, Point], catalog_size: int, budget: float, cfg: EvalConfig
) -> tuple[float, float, list[dict[str, Any]]]:
    """The chosen decay, the NDCG@10 floor, and one summary row per decay."""
    base = results[1.0].ndcg
    floor = (1.0 - budget) * mean(base)
    chosen, rows = 1.0, []
    for decay, point in results.items():
        ndcg = mean(point.ndcg)
        lo, hi = paired_lift_ci(
            point.ndcg, base, samples=cfg.evaluation.bootstrap_samples, seed=cfg.evaluation.seed
        )
        if ndcg >= floor:
            chosen = min(chosen, decay)
        rows.append(
            {
                "decay": decay,
                "ndcg@10": ndcg,
                "ndcg_lift": ndcg / mean(base) - 1.0 if mean(base) else 0.0,
                "ndcg_lift_ci95": [lo, hi],
                "recall@10": mean(point.recall),
                "diversity@10": mean(point.entropy),
                "coverage@10": len(point.shown) / max(1, catalog_size),
            }
        )
    return chosen, floor, rows


def main(argv: list[str] | None = None) -> None:
    """CLI: fit the ranker before validation, sweep the decays, write the report."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path("data/retailrocket/offline"))
    parser.add_argument("--config", type=Path, default=Path("configs/retailrocket/ranking.yaml"))
    parser.add_argument("--catalog", type=Path, default=Path("data/retailrocket/catalog.json"))
    parser.add_argument("--source", choices=CANDIDATE_SOURCES, default="two_tower")
    parser.add_argument("--budget", type=float, default=0.01, help="relative NDCG@10 loss")
    parser.add_argument("--out", type=Path, default=None)
    add_override_argument(parser)
    args = parser.parse_args(argv)

    cfg = EvalConfig.load(args.config).with_overrides(parse_assignments(args.set))
    snapshot_dir = resolve_snapshot(args.root, None)
    verify_snapshot(snapshot_dir)
    dataset = build_dataset(snapshot_dir, cfg)
    categories = load_categories(args.catalog) or {}
    cutoff = dataset.boundaries.val_start
    model = RankerModel(
        cfg,
        dataset.catalog(),
        categories,
        dataset,
        PopularityModel(cfg, use_context=True),
        candidate_source=args.source,
    )
    model.fit(dataset.fit_events(cutoff), cutoff)
    requests = [r for r in dataset.requests("val", cfg.two_tower.history_len) if r.gains]
    results = sweep(ranked_lists(model, requests), [r.gains for r in requests], categories, DECAYS)
    chosen, floor, rows = summarise(results, len(dataset.catalog()), args.budget, cfg)

    lines = [
        f"# Category diversity on the validation split: ranker over {args.source} candidates",
        "",
        f"- Snapshot `{snapshot_dir.name}`, config `{cfg.hash}` (`{args.config.as_posix()}`)",
        f"- Ranker fitted before {cutoff.isoformat()}; {len(requests):,} validation requests "
        "with a positive",
        f"- Rule fixed before the run: the smallest decay with NDCG@10 at least "
        f"{1 - args.budget:.0%} of decay 1.00 ({floor:.4f})",
        f"- Chosen: **{chosen:.2f}**",
        "",
        "| Decay | NDCG@10 | Lift vs 1.00 (95% CI) | Recall@10 | Diversity@10 (bits) "
        "| Coverage@10 |",
        "|---:|---:|---|---:|---:|---:|",
        *(
            f"| {r['decay']:.2f} | {r['ndcg@10']:.4f} | {r['ndcg_lift']:+.1%} "
            f"[{r['ndcg_lift_ci95'][0]:+.1%}, {r['ndcg_lift_ci95'][1]:+.1%}] "
            f"| {r['recall@10']:.4f} | {r['diversity@10']:.3f} | {r['coverage@10']:.4f} |"
            for r in rows
        ),
        "",
    ]
    out = args.out or Path(f"reports/retailrocket/diversity_{args.source}.md")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")
    summary = {"chosen": chosen, "budget": args.budget, "results": rows}
    out.with_suffix(".json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
