"""Evaluate models on a snapshot.

python -m ranker.training.evaluate --root data/offline --config configs/baseline.yaml
"""

from __future__ import annotations

import argparse
import json
import platform
import subprocess
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ranker.offline.snapshot import resolve_snapshot, verify_snapshot
from ranker.training.baselines import Model, build_models
from ranker.training.config import EvalConfig
from ranker.training.dataset import Dataset, EvalRequest, build_dataset
from ranker.training.metrics import (
    bootstrap_ci,
    category_entropy,
    hit_rate_at_k,
    mrr,
    ndcg_at_k,
    recall_at_k,
)

REPORT_VERSION = 2
LOGGED = "logged_order"
ANN_SAMPLE = 1000


def _r(x: float) -> float:
    """Round to 6 decimals."""
    return round(float(x), 6)


def _mean(xs: Sequence[float]) -> float:
    """Arithmetic mean; 0.0 for an empty sequence."""
    return sum(xs) / len(xs) if xs else 0.0


def _rerank(model: Model | None, request: EvalRequest) -> list[str]:
    """Slate ordered by model score, or logged order if ``model`` is None."""
    if model is None:
        return list(request.slate)
    scores = model.score(request, request.slate)
    order = sorted(range(len(request.slate)), key=lambda i: (-scores[i], i))
    return [request.slate[i] for i in order]


def score_requests(
    model: Model | None,
    requests: list[EvalRequest],
    cfg: EvalConfig,
    catalog_size: int,
    categories: dict[str, str] | None,
) -> dict[str, Any]:
    """Metrics for one model over ``requests``; ``model=None`` scores logged order."""
    ev = cfg.evaluation
    ks = sorted(ev.retrieval_k)
    max_k = max(ks)
    per_req: dict[str, list[float]] = {}
    shown: set[str] = set()
    entropy: list[float] = []
    exact_rank = getattr(model, "exact_rank", None)
    ann: list[float] = []

    for req in requests:
        gains = req.gains
        reranked = _rerank(model, req)
        per_req.setdefault(f"rerank_ndcg@{ev.rerank_k}", []).append(
            ndcg_at_k(reranked, gains, ev.rerank_k)
        )
        if model is None:
            continue
        ranked = model.rank(req, max_k)
        for k in ks:
            per_req.setdefault(f"recall@{k}", []).append(recall_at_k(ranked, gains, k))
        per_req.setdefault("ndcg@10", []).append(ndcg_at_k(ranked, gains, 10))
        per_req.setdefault("hit_rate@10", []).append(hit_rate_at_k(ranked, gains, 10))
        per_req.setdefault("mrr", []).append(mrr(ranked, gains))
        shown.update(ranked[:10])
        if exact_rank is not None and len(ann) < ANN_SAMPLE:
            exact = exact_rank(req, max_k)
            if exact:
                ann.append(len(set(exact) & set(ranked)) / len(exact))
        if categories:
            entropy.append(category_entropy(ranked[:10], categories))

    out: dict[str, Any] = {name: _r(_mean(vals)) for name, vals in sorted(per_req.items())}
    for name in ("ndcg@10", f"rerank_ndcg@{ev.rerank_k}"):
        if name in per_req:
            lo, hi = bootstrap_ci(per_req[name], samples=ev.bootstrap_samples, seed=ev.seed)
            out[f"{name}_ci95"] = [_r(lo), _r(hi)]
    if ann:
        out[f"ann_recall@{max_k}"] = _r(_mean(ann))
    if model is not None:
        out["coverage@10"] = _r(len(shown) / catalog_size) if catalog_size else 0.0
        if categories:
            out["diversity@10"] = _r(_mean(entropy))
    return out


def evaluate_split(
    dataset: Dataset,
    models: list[Model],
    split: str,
    cutoff: datetime,
    *,
    cfg: EvalConfig,
    catalog_size: int,
    categories: dict[str, str] | None,
) -> dict[str, Any]:
    """Fit every model before ``cutoff`` and score them on ``split``, per segment."""
    events = dataset.fit_events(cutoff)
    for model in models:
        model.fit(events, cutoff)

    requests = [r for r in dataset.requests(split, cfg.two_tower.history_len) if r.gains]
    segments: dict[str, list[EvalRequest]] = {"all": requests}
    if split == "test":
        segments["warm"] = [r for r in requests if not r.cold_user]
        segments["cold_user"] = [r for r in requests if r.cold_user]

    result: dict[str, Any] = {
        "fit_cutoff": cutoff.isoformat(),
        "fit_events": len(events),
        "segments": {},
    }
    for segment, reqs in segments.items():
        with_history = sum(1 for r in reqs if r.history)
        block: dict[str, Any] = {
            "requests": len(reqs),
            "with_history": _r(with_history / len(reqs)) if reqs else 0.0,
            "models": {},
        }
        candidates: list[Model | None] = [None, *models]
        for candidate in candidates:
            name = LOGGED if candidate is None else candidate.name
            block["models"][name] = score_requests(candidate, reqs, cfg, catalog_size, categories)
        result["segments"][segment] = block
    return result


def check_gates(results: dict[str, Any], cfg: EvalConfig) -> list[dict[str, Any]]:
    """Evaluate each configured gate against the results."""
    out = []
    for g in cfg.gates:
        models = results[g.split]["segments"][g.segment]["models"]
        value = models[g.model][g.metric]
        baseline_values = {b: models[b][g.metric] for b in g.baselines}
        best = max(baseline_values, key=baseline_values.__getitem__)
        base = baseline_values[best]
        lift = (value / base - 1.0) if base else float("inf")
        out.append(
            {
                "model": g.model,
                "metric": g.metric,
                "split": g.split,
                "segment": g.segment,
                "value": _r(value),
                "baseline": best,
                "baseline_value": _r(base),
                "lift": _r(lift),
                "min_lift": g.min_lift,
                "passed": lift >= g.min_lift - 1e-9,
            }
        )
    return out


def _git_output(*args: str) -> str:
    """Stripped stdout of one git command."""
    return subprocess.run(
        ["git", *args], capture_output=True, text=True, check=True, timeout=5
    ).stdout.strip()


def _git() -> dict[str, Any]:
    """Current commit sha and dirty flag, or ``unknown`` outside a git checkout."""
    try:
        return {
            "sha": _git_output("rev-parse", "HEAD"),
            "dirty": bool(_git_output("status", "--porcelain")),
        }
    except (OSError, subprocess.SubprocessError):
        return {"sha": "unknown", "dirty": None}


def run(snapshot_dir: Path, cfg: EvalConfig, catalog_path: Path | None = None) -> dict[str, Any]:
    """Verify the snapshot, build the dataset, and evaluate val and test into one report."""
    manifest = verify_snapshot(snapshot_dir)
    dataset = build_dataset(snapshot_dir, cfg)

    categories: dict[str, str] | None = None
    if catalog_path is not None and catalog_path.exists():
        raw = json.loads(catalog_path.read_text(encoding="utf-8"))
        categories = {
            str(k): str(v.get("category_id"))
            for k, v in raw.items()
            if isinstance(v, dict) and v.get("category_id") is not None
        }
    catalog = dataset.catalog()
    models = build_models(cfg, catalog, categories)
    b = dataset.boundaries
    results = {
        split: evaluate_split(
            dataset,
            models,
            split,
            cutoff,
            cfg=cfg,
            catalog_size=len(catalog),
            categories=categories,
        )
        for split, cutoff in (("val", b.val_start), ("test", b.test_start))
    }

    return {
        "report_version": REPORT_VERSION,
        "snapshot": {
            "id": manifest.snapshot_id,
            "sha256": manifest.sha256,
            "rows": manifest.rows,
            "window": [manifest.min_ts, manifest.max_ts],
        },
        "config_hash": cfg.hash,
        "config": cfg.to_dict(),
        "dataset": {**dataset.stats, "boundaries": b.to_dict(), "catalog_size": len(catalog)},
        "results": results,
        "gates": check_gates(results, cfg),
        "provenance": {
            "generated_at": datetime.now(UTC).isoformat(),
            "git": _git(),
            "python": platform.python_version(),
            "pyarrow": manifest.pyarrow_version,
            "duckdb": manifest.duckdb_version,
        },
    }


def reproducible_part(report: dict[str, Any]) -> dict[str, Any]:
    """The report without ``provenance``."""
    return {k: v for k, v in report.items() if k != "provenance"}


def to_markdown(report: dict[str, Any]) -> str:
    """Render the report as markdown tables, one per split and segment."""
    cfg = report["config"]["evaluation"]
    rk = f"rerank_ndcg@{cfg['rerank_k']}"
    ks = sorted(cfg["retrieval_k"])
    ann = f"ann_recall@{max(ks)}"
    lines = [
        "# Evaluation report",
        "",
        f"- Snapshot `{report['snapshot']['id']}` "
        f"({report['snapshot']['rows']:,} events, "
        f"{report['snapshot']['window'][0][:10]} to {report['snapshot']['window'][1][:10]})",
        f"- Config `{report['config_hash']}`",
        f"- Label maturity {report['dataset']['label_maturity']:.1%}, "
        f"attribution rate {report['dataset']['attribution_rate']:.1%}, "
        f"catalog {report['dataset']['catalog_size']:,} items, "
        f"{report['dataset']['cold_users']} cold-start users held out",
        "",
    ]
    for split, res in report["results"].items():
        for segment, block in res["segments"].items():
            lines += [
                f"## {split} / {segment}",
                "",
                f"{block['requests']:,} requests with a positive, "
                f"{block['with_history']:.1%} with prior history.",
                "",
                "| model | NDCG@10 (95% CI) | "
                + " | ".join(f"Recall@{k}" for k in ks)
                + " | HitRate@10 | MRR | Rerank NDCG@10 | Coverage@10 | Diversity@10"
                + f" | ANN Recall@{max(ks)} |",
                "|---|---|" + "---:|" * (len(ks) + 6),
            ]
            for name, m in block["models"].items():

                def f(key: str, m: dict[str, Any] = m) -> str:
                    """Format one metric to 4 decimals, or an en dash if the model lacks it."""
                    return f"{m[key]:.4f}" if key in m else "–"

                ndcg = (
                    f"{m['ndcg@10']:.4f} [{m['ndcg@10_ci95'][0]:.4f}, {m['ndcg@10_ci95'][1]:.4f}]"
                    if "ndcg@10" in m
                    else "–"
                )
                lines.append(
                    f"| {name} | {ndcg} | "
                    + " | ".join(f(f"recall@{k}") for k in ks)
                    + f" | {f('hit_rate@10')} | {f('mrr')} | {f(rk)} | "
                    f"{f('coverage@10')} | {f('diversity@10')} | {f(ann)} |"
                )
            lines.append("")
    if report.get("gates"):
        lines += [
            "## Gates",
            "",
            "| model | metric | split / segment | value | best baseline | lift | required "
            "| result |",
            "|---|---|---|---:|---|---:|---:|---|",
        ]
        for g in report["gates"]:
            lines.append(
                f"| {g['model']} | {g['metric']} | {g['split']} / {g['segment']} | "
                f"{g['value']:.4f} | {g['baseline']} ({g['baseline_value']:.4f}) | "
                f"{g['lift']:+.1%} | {g['min_lift']:+.1%} | {'PASS' if g['passed'] else 'FAIL'} |"
            )
        lines.append("")
    lines += [
        "`logged_order` is the slate in the order it was shown. Models with history "
        "fall back to context popularity for requests without it.",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    """CLI: evaluate and write JSON and markdown reports."""
    parser = argparse.ArgumentParser(description="Evaluate models on a snapshot")
    parser.add_argument("--root", type=Path, default=Path("data/offline"))
    parser.add_argument("--snapshot", default=None, help="snapshot id (default: LATEST)")
    parser.add_argument("--config", type=Path, default=Path("configs/baseline.yaml"))
    parser.add_argument("--catalog", type=Path, default=Path("data/catalog.json"))
    parser.add_argument("--out", type=Path, default=Path("reports/baseline"))
    parser.add_argument("--no-gates", action="store_true", help="report gates but do not fail")
    parser.add_argument(
        "--check",
        action="store_true",
        help="run twice and fail unless the reproducible part is identical",
    )
    args = parser.parse_args(argv)

    cfg = EvalConfig.load(args.config)
    snapshot_dir = resolve_snapshot(args.root, args.snapshot)
    report = run(snapshot_dir, cfg, args.catalog)

    if args.check:
        again = run(snapshot_dir, cfg, args.catalog)
        if reproducible_part(again) != reproducible_part(report):
            print("REPRODUCIBILITY CHECK FAILED: two runs disagree", file=sys.stderr)
            sys.exit(1)
        print("reproducibility check passed: two runs are identical")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    json_path = args.out.with_suffix(".json")
    md_path = args.out.with_suffix(".md")
    json_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    md = to_markdown(report)
    md_path.write_text(md, encoding="utf-8")
    print(md)
    print(f"wrote {json_path} and {md_path}")
    failed = [g for g in report["gates"] if not g["passed"]]
    if failed and not args.no_gates:
        for g in failed:
            print(f"GATE FAILED: {g['model']} {g['metric']} lift {g['lift']:+.1%}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
