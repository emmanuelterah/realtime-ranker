"""Validation NDCG@10 of the ranker by number of trees, to choose ``ranker.n_estimators``.

    python scripts/ranker_rounds.py --split val

The ranker's training window before the split's cutoff is cut into contiguous
blocks of requests. Each block in turn is held out while the others train, and
the held-out NDCG@10 after every tree is averaged over blocks and seeds. Run it
on ``val`` only: choosing on ``test`` would tune to the test period.
"""

from __future__ import annotations

import argparse
import dataclasses
import gc
from pathlib import Path
from typing import Any

import lightgbm as lgb
import numpy as np

from ranker.data.catalog import load_categories
from ranker.offline.snapshot import resolve_snapshot, verify_snapshot
from ranker.training.baselines import PopularityModel
from ranker.training.config import (
    EvalConfig,
    RankerConfig,
    add_override_argument,
    parse_assignments,
)
from ranker.training.dataset import build_dataset
from ranker.training.ranker import (
    CANDIDATE_SOURCES,
    GroupedRows,
    RankerModel,
    lgb_datasets,
    lgb_params,
)


def ndcg_curve(train: GroupedRows, valid: GroupedRows, cfg: RankerConfig, trees: int) -> np.ndarray:
    """Validation NDCG@10 after each of ``trees`` trees."""
    dtrain, dvalid = lgb_datasets(train, valid)
    evals: dict[str, Any] = {}
    lgb.train(
        lgb_params(cfg),
        dtrain,
        num_boost_round=trees,
        valid_sets=[dvalid],
        valid_names=["valid"],
        callbacks=[lgb.record_evaluation(evals)],
    )
    return np.asarray(evals["valid"]["ndcg@10"])


def blocked_curve(rows: GroupedRows, cfg: RankerConfig, folds: int, trees: int) -> np.ndarray:
    """Mean held-out NDCG@10 per tree over ``folds`` contiguous blocks of requests."""
    blocks = np.array_split(np.arange(len(rows.groups)), folds)
    curves = []
    for block in blocks:
        held = set(block.tolist())
        rest = [i for i in range(len(rows.groups)) if i not in held]
        curves.append(ndcg_curve(rows.select(rest), rows.select(block.tolist()), cfg, trees))
    return np.mean(curves, axis=0)


def main(argv: list[str] | None = None) -> None:
    """CLI: print the averaged curve, its smoothed maximum and the plateau around it."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path("data/offline"))
    parser.add_argument("--snapshot", default=None)
    parser.add_argument("--config", type=Path, default=Path("configs/ranking.yaml"))
    parser.add_argument("--catalog", type=Path, default=Path("data/catalog.json"))
    parser.add_argument("--split", choices=("val", "test"), default="val")
    parser.add_argument("--seeds", type=int, nargs="+", default=[13, 1, 2])
    parser.add_argument("--folds", type=int, default=5)
    parser.add_argument("--trees", type=int, default=300)
    parser.add_argument("--smooth", type=int, default=11, help="moving-average width, odd")
    parser.add_argument("--tolerance", type=float, default=0.001)
    parser.add_argument(
        "--source", choices=CANDIDATE_SOURCES, default="two_tower", help="candidate model"
    )
    add_override_argument(parser)
    args = parser.parse_args(argv)

    cfg = EvalConfig.load(args.config).with_overrides(parse_assignments(args.set))
    snapshot_dir = resolve_snapshot(args.root, args.snapshot)
    verify_snapshot(snapshot_dir)
    dataset = build_dataset(snapshot_dir, cfg)
    b = dataset.boundaries
    cutoff = b.val_start if args.split == "val" else b.test_start
    model = RankerModel(
        cfg,
        dataset.catalog(),
        load_categories(args.catalog),
        dataset,
        PopularityModel(cfg, use_context=True),
        candidate_source=args.source,
    )
    train, valid = model.training_rows(dataset.fit_events(cutoff), cutoff)
    rows = train.concat(valid)
    del train, valid, model, dataset
    gc.collect()

    curves = [
        blocked_curve(rows, dataclasses.replace(cfg.ranker, seed=seed), args.folds, args.trees)
        for seed in args.seeds
    ]
    mean = np.mean(curves, axis=0)
    half = args.smooth // 2
    smooth = np.convolve(mean, np.ones(args.smooth) / args.smooth, mode="valid")
    best = float(smooth.max())
    plateau = [i + half + 1 for i, v in enumerate(smooth) if v >= best - args.tolerance]

    print(
        f"{len(rows.groups):,} requests, {args.source} candidates, "
        f"{args.folds} blocks, seeds {args.seeds}"
    )
    print("trees  NDCG@10")
    for t in (1, 10, 20, 40, 60, 80, 100, 120, 150, 200, 300):
        if t <= args.trees:
            print(f"{t:>5}  {mean[t - 1]:.4f}")
    print(f"smoothed maximum {best:.4f} at {int(smooth.argmax()) + half + 1} trees")
    print(f"within {args.tolerance} of it: {plateau[0]} to {plateau[-1]} trees")


if __name__ == "__main__":
    main()
