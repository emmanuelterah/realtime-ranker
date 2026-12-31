"""Validation recall on positives whose item had no event before the cutoff, by model variant.

    python scripts/new_items.py --variants tt=two_tower tokens=two_tower:item_tokens=PATH

Each variant is the two-tower model of the config with the given overrides, fitted
before the validation split. A positive is new when its item has no event in the
fitted events, so the model has no id embedding for it and places it from its
category and, with property tokens, its tokens. The test split is never read.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import yaml

from ranker.data.catalog import load_categories
from ranker.offline.snapshot import resolve_snapshot, verify_snapshot
from ranker.training.baselines import build_models
from ranker.training.config import EvalConfig
from ranker.training.dataset import EvalRequest, build_dataset

DEPTH = 100


def parse_variant(text: str) -> tuple[str, dict[str, Any]]:
    """``name=model[:key=value,...]`` as a name and a config override of ``two_tower``."""
    name, _, spec = text.partition("=")
    _, _, sets = spec.partition(":")
    overrides = {}
    for part in filter(None, sets.split(",")):
        key, _, value = part.partition("=")
        overrides[key] = yaml.safe_load(value)
    return name, {"two_tower": overrides} if overrides else {}


def recalls(
    lists: dict[str, list[str]], requests: Sequence[EvalRequest], new: set[str]
) -> tuple[float, float, int]:
    """(recall over new-item positives, recall over all positives, new-item positives)."""
    found_new = total_new = found_all = total_all = 0
    for r in requests:
        top = set(lists[r.request_id])
        for item in r.gains:
            hit = item in top
            found_all += hit
            total_all += 1
            if item in new:
                found_new += hit
                total_new += 1
    return found_new / max(total_new, 1), found_all / max(total_all, 1), total_new


def main(argv: list[str] | None = None) -> None:
    """CLI: write a markdown table of new-item and overall recall per variant."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--variants", nargs="+", required=True)
    parser.add_argument("--root", type=Path, default=Path("data/retailrocket/offline"))
    parser.add_argument("--snapshot", default=None)
    parser.add_argument("--config", type=Path, default=Path("configs/retailrocket/retrieval.yaml"))
    parser.add_argument("--catalog", type=Path, default=Path("data/retailrocket/catalog.json"))
    parser.add_argument("--out", type=Path, default=Path("reports/retailrocket/new_items.md"))
    args = parser.parse_args(argv)

    base = EvalConfig.load(args.config).with_overrides({"models": ["two_tower"], "gates": []})
    snapshot_dir = resolve_snapshot(args.root, args.snapshot)
    verify_snapshot(snapshot_dir)
    dataset = build_dataset(snapshot_dir, base)
    cutoff = dataset.boundaries.val_start
    categories = load_categories(args.catalog) or None
    events = dataset.fit_events(cutoff)
    seen = {e["item_id"] for e in events}

    def validation_requests(cfg: EvalConfig) -> list[EvalRequest]:
        """Requests with the history length the variant config uses."""
        return [r for r in dataset.requests("val", cfg.two_tower.history_len) if r.gains]

    base_requests = validation_requests(base)
    new = {i for r in base_requests for i in r.gains} - seen

    rows = []
    for text in args.variants:
        name, overrides = parse_variant(text)
        cfg = base.with_overrides(overrides)
        requests = validation_requests(cfg)
        (model,) = build_models(cfg, dataset.catalog(), categories, dataset)
        model.fit(events, cutoff)
        lists = {r.request_id: model.rank(r, DEPTH) for r in requests}
        new_recall, all_recall, count = recalls(lists, requests, new)
        rows.append(f"| {name} | `{overrides}` | {new_recall:.4f} | {all_recall:.4f} | {count:,} |")
        print(rows[-1], flush=True)

    report = "\n".join(
        [
            "# Recall on new items, validation split",
            "",
            f"- Snapshot `{snapshot_dir.name}`, base config `{base.hash}`",
            f"- Fitted before {cutoff.isoformat()}; {len(base_requests):,} validation requests "
            f"with a positive; {len(new):,} of their positive items had no event before",
            "- Recall@100 is the share of positives found in the request's top 100.",
            "",
            "| variant | overrides | Recall@100, new items | Recall@100, all "
            "| new-item positives |",
            "|---|---|---:|---:|---:|",
            *rows,
            "",
        ]
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(report, encoding="utf-8")


if __name__ == "__main__":
    main()
