"""Tests for evaluation gates."""

from __future__ import annotations

from ranker.training.config import EvalConfig, Gate
from ranker.training.evaluate import check_gates


def _results(model: float, a: float, b: float) -> dict:
    """Results with one metric for a model and two baselines."""
    models = {"m": {"recall@100": model}, "a": {"recall@100": a}, "b": {"recall@100": b}}
    return {"test": {"segments": {"all": {"models": models}}}}


def test_gate_compares_against_the_best_baseline() -> None:
    """Lift is relative to the strongest baseline."""
    cfg = EvalConfig(gates=(Gate("m", "recall@100", ("a", "b"), 0.10),))
    gates = check_gates(_results(0.88, 0.70, 0.80), cfg)
    assert len(gates) == 1
    gate = gates[0]
    assert gate["baseline"] == "b"
    assert gate["lift"] == 0.1
    assert gate["passed"]


def test_gate_fails_below_required_lift() -> None:
    """A lift under ``min_lift`` fails."""
    cfg = EvalConfig(gates=(Gate("m", "recall@100", ("a",), 0.10),))
    assert not check_gates(_results(0.85, 0.80, 0.0), cfg)[0]["passed"]


def test_gates_parse_from_yaml_dict() -> None:
    """Gates load from config dicts with list baselines."""
    cfg = EvalConfig.from_dict(
        {"gates": [{"model": "m", "metric": "recall@100", "baselines": ["a"], "min_lift": 0.1}]}
    )
    assert cfg.gates == (Gate("m", "recall@100", ("a",), 0.1),)


def test_absolute_gate_passes_under_the_ceiling() -> None:
    """A ``max_value`` gate compares the value itself, not a lift."""
    models = {"m": {"ece": 0.03}}
    results = {"test": {"segments": {"all": {"models": models}}}}
    cfg = EvalConfig(gates=(Gate("m", "ece", max_value=0.05),))
    gate = check_gates(results, cfg)[0]
    assert gate["passed"] and gate["max_value"] == 0.05 and "lift" not in gate
    models["m"]["ece"] = 0.06
    assert not check_gates(results, cfg)[0]["passed"]


def test_relative_gate_reports_paired_interval() -> None:
    """With per-request values, a relative gate carries a lift interval."""
    results = _results(0.9, 0.8, 0.0)
    per = {"m": {"recall@100": [1.0, 0.8, 0.9] * 30}, "a": {"recall@100": [0.8, 0.8, 0.8] * 30}}
    results["test"]["_per_request"] = {"all": per}
    gate = check_gates(results, EvalConfig(gates=(Gate("m", "recall@100", ("a",), 0.05),)))[0]
    lo, hi = gate["lift_ci95"]
    assert lo <= gate["lift"] <= hi
