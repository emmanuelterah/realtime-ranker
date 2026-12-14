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
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ranker.data.catalog import load_categories
from ranker.offline.snapshot import resolve_snapshot, verify_snapshot
from ranker.training.baselines import Model, build_models
from ranker.training.config import EvalConfig, add_override_argument, parse_assignments
from ranker.training.dataset import Dataset, EvalRequest, build_dataset
from ranker.training.metrics import (
    bootstrap_ci,
    category_entropy,
    expected_calibration_error,
    hit_rate_at_k,
    mrr,
    ndcg_at_k,
    paired_lift_ci,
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


@dataclass
class _Calibration:
    """Predicted probabilities and binary outcomes, over all candidates and each top 10."""

    probs: list[float] = field(default_factory=list)
    outcomes: list[int] = field(default_factory=list)
    probs_top: list[float] = field(default_factory=list)
    outcomes_top: list[int] = field(default_factory=list)

    def add(self, probs: list[float], outcomes: list[int]) -> None:
        """Add one request's candidates, best first."""
        self.probs += probs
        self.outcomes += outcomes
        self.probs_top += probs[:10]
        self.outcomes_top += outcomes[:10]

    def summary(self) -> dict[str, float]:
        """ECE overall and at 10, mean prediction and positive rate; empty without data."""
        if not self.probs:
            return {}
        return {
            "ece": _r(expected_calibration_error(self.probs, self.outcomes)),
            "ece@10": _r(expected_calibration_error(self.probs_top, self.outcomes_top)),
            "mean_predicted": _r(_mean(self.probs)),
            "positive_rate": _r(_mean([float(y) for y in self.outcomes])),
        }


def _ranking_metrics(ranked: list[str], gains: dict[str, int], ks: list[int]) -> dict[str, float]:
    """Recall at each k, NDCG@10, hit rate@10 and MRR for one request."""
    out = {f"recall@{k}": recall_at_k(ranked, gains, k) for k in ks}
    out["ndcg@10"] = ndcg_at_k(ranked, gains, 10)
    out["hit_rate@10"] = hit_rate_at_k(ranked, gains, 10)
    out["mrr"] = mrr(ranked, gains)
    return out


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
    calibration_pairs = getattr(model, "calibration_pairs", None)
    calibration = _Calibration()

    for req in requests:
        gains = req.gains
        reranked = _rerank(model, req)
        per_req.setdefault(f"rerank_ndcg@{ev.rerank_k}", []).append(
            ndcg_at_k(reranked, gains, ev.rerank_k)
        )
        if model is None:
            continue
        ranked = model.rank(req, max_k)
        for name, value in _ranking_metrics(ranked, gains, ks).items():
            per_req.setdefault(name, []).append(value)
        shown.update(ranked[:10])
        if calibration_pairs is not None:
            calibration.add(*calibration_pairs(req))
        if exact_rank is not None and len(ann) < ANN_SAMPLE:
            exact = exact_rank(req, max_k)
            if exact:
                ann.append(len(set(exact) & set(ranked)) / len(exact))
        if categories:
            entropy.append(category_entropy(ranked[:10], categories))
            per_req.setdefault("diversity@10", []).append(entropy[-1])

    out: dict[str, Any] = {name: _r(_mean(vals)) for name, vals in sorted(per_req.items())}
    for name in ("ndcg@10", f"rerank_ndcg@{ev.rerank_k}"):
        if name in per_req:
            lo, hi = bootstrap_ci(per_req[name], samples=ev.bootstrap_samples, seed=ev.seed)
            out[f"{name}_ci95"] = [_r(lo), _r(hi)]
    if ann:
        out[f"ann_recall@{max_k}"] = _r(_mean(ann))
    out.update(calibration.summary())
    out["_per_request"] = per_req
    if model is not None:
        out["coverage@10"] = _r(len(shown) / catalog_size) if catalog_size else 0.0
        if categories:
            out["diversity@10"] = _r(_mean(entropy))
    return out


def _diagnostics(models: list[Model]) -> dict[str, Any]:
    """Training diagnostics from the models that report them."""
    out = {}
    for model in models:
        report = getattr(model, "diagnostics", None)
        if callable(report):
            out[model.name] = report()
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
        "diagnostics": _diagnostics(models),
        "segments": {},
    }
    per_request: dict[str, dict[str, dict[str, list[float]]]] = {s: {} for s in segments}
    result["_per_request"] = per_request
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
            scored = score_requests(candidate, reqs, cfg, catalog_size, categories)
            per_request[segment][name] = scored.pop("_per_request")
            block["models"][name] = scored
        result["segments"][segment] = block
    return result


def check_gates(results: dict[str, Any], cfg: EvalConfig) -> list[dict[str, Any]]:
    """Evaluate each configured gate against the results.

    Relative gates also report a paired bootstrap interval for the lift when
    per-request values are available.
    """
    out = []
    for g in cfg.gates:
        split = results[g.split]
        models = split["segments"][g.segment]["models"]
        value = models[g.model][g.metric]
        entry: dict[str, Any] = {
            "model": g.model,
            "metric": g.metric,
            "split": g.split,
            "segment": g.segment,
            "value": _r(value),
        }
        if g.max_value is not None:
            entry.update(max_value=g.max_value, passed=value <= g.max_value + 1e-12)
            out.append(entry)
            continue
        baseline_values = {b: models[b][g.metric] for b in g.baselines}
        best = max(baseline_values, key=baseline_values.__getitem__)
        base = baseline_values[best]
        lift = (value / base - 1.0) if base else float("inf")
        entry.update(
            baseline=best,
            baseline_value=_r(base),
            lift=_r(lift),
            min_lift=g.min_lift,
            passed=lift >= g.min_lift - 1e-9,
        )
        per = split.get("_per_request", {}).get(g.segment, {})
        if g.metric in per.get(g.model, {}) and g.metric in per.get(best, {}):
            lo, hi = paired_lift_ci(
                per[g.model][g.metric],
                per[best][g.metric],
                samples=cfg.evaluation.bootstrap_samples,
                seed=cfg.evaluation.seed,
            )
            entry["lift_ci95"] = [_r(lo), _r(hi)]
        out.append(entry)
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

    categories = (load_categories(catalog_path) if catalog_path else {}) or None
    catalog = dataset.catalog()
    models = build_models(cfg, catalog, categories, dataset)
    b = dataset.boundaries
    results: dict[str, Any] = {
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
    gates = check_gates(results, cfg)
    for res in results.values():
        res.pop("_per_request", None)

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
        "gates": gates,
        "results": results,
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


def _gate_row(g: dict[str, Any]) -> str:
    """One markdown table row for a gate result."""
    result = "PASS" if g["passed"] else "FAIL"
    where = f"{g['split']} / {g['segment']}"
    if "max_value" in g:
        return (
            f"| {g['model']} | {g['metric']} | {where} | {g['value']:.4f} | – | – "
            f"| ≤ {g['max_value']:.4f} | {result} |"
        )
    ci = g.get("lift_ci95")
    lift = f"{g['lift']:+.1%}" + (f" [{ci[0]:+.1%}, {ci[1]:+.1%}]" if ci else "")
    return (
        f"| {g['model']} | {g['metric']} | {where} | {g['value']:.4f} | "
        f"{g['baseline']} ({g['baseline_value']:.4f}) | {lift} | {g['min_lift']:+.1%} | {result} |"
    )


def _diagnostics_lines(report: dict[str, Any]) -> list[str]:
    """Markdown for model diagnostics on the test split: calibration and feature importance."""
    test = report["results"]["test"]
    lines: list[str] = []
    for name, diag in test.get("diagnostics", {}).items():
        if not diag:
            continue
        m = test["segments"]["all"]["models"].get(name, {})
        lines += [
            f"## {name} diagnostics (test fit)",
            "",
            f"- {diag['trees']} trees trained on {diag['train_groups']:,} requests; "
            f"calibrated on the next {diag['valid_groups']:,} "
            f"(validation NDCG@10 {diag['valid_ndcg@10']:.4f}).",
        ]
        if "ece" in m:
            lines.append(
                f"- Calibration: ECE {m['ece']:.4f} over all candidates, "
                f"{m['ece@10']:.4f} over each top 10; mean predicted "
                f"{m['mean_predicted']:.4f} against a positive rate of {m['positive_rate']:.4f}."
            )
        gain, shap = diag["importance_gain"], diag["mean_abs_shap"]
        top = [f for f, _ in sorted(gain.items(), key=lambda kv: (-kv[1], kv[0]))[:10]]
        lines += ["", "| feature | gain | mean abs SHAP |", "|---|---:|---:|"]
        lines += [f"| {f} | {gain[f]:,.1f} | {shap[f]:.4f} |" for f in top]
        lines.append("")
    return lines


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
            "| model | metric | split / segment | value | compared with | lift (95% CI) "
            "| required | result |",
            "|---|---|---|---:|---|---:|---:|---|",
        ]
        for g in report["gates"]:
            lines.append(_gate_row(g))
        lines.append("")
    lines += _diagnostics_lines(report)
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
    add_override_argument(parser)
    parser.add_argument(
        "--check",
        action="store_true",
        help="run twice and fail unless the reproducible part is identical",
    )
    args = parser.parse_args(argv)

    cfg = EvalConfig.load(args.config).with_overrides(parse_assignments(args.set))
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
