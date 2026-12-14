"""Validation recall of ALS, two-tower and their union, to decide the ranker's candidate source.

    python scripts/candidate_union.py --config configs/retailrocket/retrieval.yaml

Both models are fitted before the validation split and scored on validation
requests only. A union is compared with each model alone at the same average
number of candidates, since a larger candidate set finds more by size alone.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

from ranker.data.catalog import load_categories
from ranker.offline.snapshot import resolve_snapshot, verify_snapshot
from ranker.training.baselines import Model, build_models
from ranker.training.config import EvalConfig, add_override_argument, parse_assignments
from ranker.training.dataset import EvalRequest, build_dataset

DEPTH = 200
UNIONS = ((50, 50), (75, 75), (100, 100), (100, 50), (50, 100))


def found(candidates: set[str], gains: dict[str, int]) -> float:
    """Fraction of the request's positive items in ``candidates``."""
    relevant = [i for i, g in gains.items() if g > 0]
    return sum(1 for i in relevant if i in candidates) / len(relevant)


def mean(values: Sequence[float]) -> float:
    """Arithmetic mean; 0.0 for an empty sequence."""
    return sum(values) / len(values) if values else 0.0


def ranked_lists(model: Model, requests: list[EvalRequest], depth: int) -> dict[str, list[str]]:
    """Each request's top ``depth`` items from ``model``, by request id."""
    return {r.request_id: model.rank(r, depth) for r in requests}


Lists = dict[str, dict[str, list[str]]]


def recall_alone(lists: Lists, requests: list[EvalRequest], name: str, k: int) -> float:
    """Mean recall of model ``name``'s top ``k``."""
    return mean([found(set(lists[name][r.request_id][:k]), r.gains) for r in requests])


def union_row(lists: Lists, requests: list[EvalRequest], k_als: int, k_tt: int) -> str:
    """One markdown row: the union of ALS top ``k_als`` and two-tower top ``k_tt``."""
    sizes, recalls, als_only, tt_only, both = [], [], [], [], []
    for r in requests:
        a = set(lists["als"][r.request_id][:k_als])
        t = set(lists["two_tower"][r.request_id][:k_tt])
        sizes.append(len(a | t))
        recalls.append(found(a | t, r.gains))
        both.append(found(a & t, r.gains))
        als_only.append(found(a - t, r.gains))
        tt_only.append(found(t - a, r.gains))
    size = round(mean(sizes))
    return (
        f"| ALS {k_als} ∪ two-tower {k_tt} | {mean(sizes):.1f} | {mean(recalls):.4f} "
        f"| {recall_alone(lists, requests, 'als', size):.4f} "
        f"| {recall_alone(lists, requests, 'two_tower', size):.4f} "
        f"| {mean(both):.4f} | {mean(als_only):.4f} | {mean(tt_only):.4f} |"
    )


def to_markdown(lists: Lists, requests: list[EvalRequest], header: list[str]) -> str:
    """The report: each model alone at several depths, then each union."""
    lines = [
        *header,
        "",
        "| Model alone | Recall@50 | Recall@100 | Recall@150 | Recall@200 |",
        "|---|---:|---:|---:|---:|",
    ]
    for name in ("als", "two_tower"):
        cells = " | ".join(
            f"{recall_alone(lists, requests, name, k):.4f}" for k in (50, 100, 150, 200)
        )
        lines.append(f"| {name} | {cells} |")
    lines += [
        "",
        "Each union is compared with each model alone at the union's mean size. The last three "
        "columns split the union's recall by which model found the positive.",
        "",
        "| Union | Mean size | Union recall | ALS alone, same size | Two-tower alone, same size "
        "| Found by both | ALS only | Two-tower only |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
        *(union_row(lists, requests, k_als, k_tt) for k_als, k_tt in UNIONS),
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    """CLI: print recall for each model alone and for each union, as a markdown report."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path("data/retailrocket/offline"))
    parser.add_argument("--snapshot", default=None)
    parser.add_argument("--config", type=Path, default=Path("configs/retailrocket/retrieval.yaml"))
    parser.add_argument("--catalog", type=Path, default=Path("data/retailrocket/catalog.json"))
    parser.add_argument("--out", type=Path, default=Path("reports/retailrocket/candidate_union.md"))
    add_override_argument(parser)
    args = parser.parse_args(argv)

    base = EvalConfig.load(args.config).with_overrides(parse_assignments(args.set))
    cfg = base.with_overrides({"models": ["als", "two_tower"], "gates": []})
    snapshot_dir = resolve_snapshot(args.root, args.snapshot)
    verify_snapshot(snapshot_dir)
    dataset = build_dataset(snapshot_dir, cfg)
    cutoff = dataset.boundaries.val_start
    categories = load_categories(args.catalog) or None
    als, two_tower = build_models(cfg, dataset.catalog(), categories, dataset)
    events = dataset.fit_events(cutoff)
    requests = [r for r in dataset.requests("val", cfg.two_tower.history_len) if r.gains]
    lists: Lists = {}
    for model in (als, two_tower):
        model.fit(events, cutoff)
        lists[model.name] = ranked_lists(model, requests, DEPTH)

    header = [
        "# Candidate sources on the validation split",
        "",
        f"- Snapshot `{snapshot_dir.name}`, config `{cfg.hash}` (`{args.config.as_posix()}`)",
        f"- Fitted before {cutoff.isoformat()}; {len(requests):,} validation requests "
        "with a positive",
        "- Recall is the mean share of a request's positive items in the candidate set.",
    ]
    report = to_markdown(lists, requests, header)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(report, encoding="utf-8")
    print(report)


if __name__ == "__main__":
    main()
