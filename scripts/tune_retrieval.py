"""Validation metrics for retrieval config variants, to choose ALS and two-tower settings.

    python scripts/tune_retrieval.py --grid configs/retailrocket/retrieval_grid.yaml

Each variant overrides sections of the base config, is fitted on events before
the validation split, and is scored on validation requests only. The test
split is never read.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

import yaml

from ranker.data.catalog import load_categories
from ranker.offline.snapshot import resolve_snapshot, verify_snapshot
from ranker.training.baselines import build_models
from ranker.training.config import EvalConfig
from ranker.training.dataset import Dataset, EvalRequest, build_dataset
from ranker.training.evaluate import score_requests

METRICS = ("recall@100", "recall@10", "ndcg@10", "mrr", "coverage@10")


def variant_config(base: EvalConfig, model: str, overrides: dict[str, Any]) -> EvalConfig:
    """``base`` with ``overrides`` applied, evaluating ``model`` only and without gates."""
    return base.with_overrides({**overrides, "models": [model], "gates": []})


def run_variant(
    dataset: Dataset,
    cfg: EvalConfig,
    requests: list[EvalRequest],
    catalog: list[str],
    categories: dict[str, str] | None,
) -> dict[str, Any]:
    """Fit the config's one model before the validation split and score it on ``requests``."""
    cutoff = dataset.boundaries.val_start
    (model,) = build_models(cfg, catalog, categories, dataset)
    started = time.perf_counter()
    model.fit(dataset.fit_events(cutoff), cutoff)
    fit_s = time.perf_counter() - started
    scored = score_requests(model, requests, cfg, len(catalog), categories)
    out = {m: scored[m] for m in METRICS}
    out["ndcg@10_ci95"] = scored["ndcg@10_ci95"]
    out["fit_seconds"] = round(fit_s, 1)
    return out


def previous_results(path: Path, snapshot: str, base_hash: str) -> dict[str, dict[str, Any]]:
    """Results by variant name from an earlier summary of the same snapshot and base config."""
    if not path.exists():
        return {}
    summary = json.loads(path.read_text(encoding="utf-8"))
    if summary.get("snapshot") != snapshot or summary.get("base_config") != base_hash:
        return {}
    return {r["name"]: r for r in summary["results"]}


def to_markdown(summary: dict[str, Any]) -> str:
    """The summary as a markdown table, one row per variant."""
    lines = [
        "# Retrieval tuning on the validation split",
        "",
        f"- Snapshot `{summary['snapshot']}`, base config `{summary['base_config']}`, "
        f"grid `{summary['grid']}`",
        f"- Fitted before {summary['fit_cutoff']}; scored on "
        f"{summary['requests']:,} validation requests with a positive",
        "",
        "| variant | model | overrides | Recall@100 | Recall@10 | NDCG@10 (95% CI) | MRR "
        "| Coverage@10 | fit (s) |",
        "|---|---|---|---:|---:|---|---:|---:|---:|",
    ]
    for r in summary["results"]:
        m = r["metrics"]
        ci = m["ndcg@10_ci95"]
        overrides = json.dumps(r.get("set", {}), separators=(",", ":")).replace("|", "\\|")
        lines.append(
            f"| {r['name']} | {r['model']} | `{overrides}` | {m['recall@100']:.4f} "
            f"| {m['recall@10']:.4f} | {m['ndcg@10']:.4f} [{ci[0]:.4f}, {ci[1]:.4f}] "
            f"| {m['mrr']:.4f} | {m['coverage@10']:.4f} | {m['fit_seconds']} |"
        )
    lines += ["", "Fit times are wall-clock seconds on one run and vary between machines.", ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    """CLI: score the grid's variants, merge them into the summary, write JSON and markdown.

    Variants already in an earlier summary of the same snapshot and base config
    are kept unless named with ``--only``, so the grid can be run in rounds.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path("data/retailrocket/offline"))
    parser.add_argument("--snapshot", default=None)
    parser.add_argument("--config", type=Path, default=Path("configs/retrieval.yaml"))
    parser.add_argument("--catalog", type=Path, default=Path("data/retailrocket/catalog.json"))
    parser.add_argument("--grid", type=Path, required=True)
    parser.add_argument("--only", nargs="*", default=None, help="variant names to (re)run")
    parser.add_argument("--out", type=Path, default=Path("reports/retailrocket/tuning_retrieval"))
    args = parser.parse_args(argv)

    base = EvalConfig.load(args.config)
    grid = yaml.safe_load(args.grid.read_text(encoding="utf-8"))["variants"]
    unknown = set(args.only or ()) - {v["name"] for v in grid}
    if unknown:
        raise SystemExit(f"not in the grid: {sorted(unknown)}")
    snapshot_dir = resolve_snapshot(args.root, args.snapshot)
    verify_snapshot(snapshot_dir)
    json_path = args.out.with_suffix(".json")
    done = previous_results(json_path, snapshot_dir.name, base.hash)
    todo = [v for v in grid if (v["name"] in args.only if args.only else v["name"] not in done)]

    dataset = build_dataset(snapshot_dir, base)
    catalog = dataset.catalog()
    categories = load_categories(args.catalog) or None
    requests: dict[int, list[EvalRequest]] = {}
    for variant in todo:
        cfg = variant_config(base, variant["model"], variant.get("set", {}))
        n = cfg.two_tower.history_len
        if n not in requests:
            requests[n] = [r for r in dataset.requests("val", n) if r.gains]
        metrics = run_variant(dataset, cfg, requests[n], catalog, categories)
        done[variant["name"]] = {**variant, "config_hash": cfg.hash, "metrics": metrics}
        print(
            f"{variant['name']:28s} "
            + " ".join(f"{m}={metrics[m]:.4f}" for m in METRICS)
            + f" fit={metrics['fit_seconds']}s",
            flush=True,
        )

    n_requests = sum(1 for r in dataset.requests("val", base.two_tower.history_len) if r.gains)
    summary = {
        "snapshot": snapshot_dir.name,
        "base_config": base.hash,
        "grid": str(args.grid.as_posix()),
        "fit_cutoff": dataset.boundaries.val_start.isoformat(),
        "requests": n_requests,
        "results": [done[v["name"]] for v in grid if v["name"] in done],
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    args.out.with_suffix(".md").write_text(to_markdown(summary), encoding="utf-8")
    print(f"wrote {args.out.with_suffix('.md')} ({len(summary['results'])} variants)")


if __name__ == "__main__":
    main()
