"""Tests for the A/B analysis: sample size, sample-ratio check and the planned decision."""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from helpers import impression, outcome
from ranker.common.canary import CANDIDATE, CONTROL, arm_of
from ranker.offline.abtest import Plan, analyse, decide, load_plan, required_lists, srm_p_value
from ranker.offline.outcomes import Windows, read_serve_log

WINDOWS = Windows(click_s=600, conversion_s=3600)


def _experiment(tmp_path: Path, candidate_clicks: bool) -> tuple[str, Path]:
    """Events and a request log for 400 users split 50/50 by ``exp``: half the control users
    click, and every candidate user clicks if ``candidate_clicks``, else none does."""
    start = datetime(2026, 5, 1, tzinfo=UTC)
    events, log = [], []
    for i in range(400):
        user = f"u{i}"
        arm = arm_of("exp", 0.5, user)
        version = "v2" if arm == CANDIDATE else "v1"
        request = f"r{i}"
        ts = start + timedelta(minutes=i)
        iso = ts.isoformat().replace("+00:00", "Z")
        events.append(
            {**impression(f"i{i}", user, f"item{i}", iso, request), "model_version": version}
        )
        log.append(
            {
                "ts": ts.isoformat(),
                "msg": "recommend",
                "request_id": request,
                "user_hash": user,
                "model_version": version,
                "experiment": "exp",
                "arm": arm,
                "bucket": "ranked",
                "items": [[f"item{i}", 0.5]],
            }
        )
        clicks = candidate_clicks if arm == CANDIDATE else i % 2 == 0
        if clicks:
            click_at = (ts + timedelta(seconds=10)).isoformat().replace("+00:00", "Z")
            events.append(outcome(f"o{i}", "view", user, f"item{i}", click_at))
    events.append(outcome("late", "view", "nobody", "none", "2026-05-05T00:00:00Z"))
    events_path = tmp_path / "events.jsonl"
    events_path.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")
    log_path = tmp_path / "api.jsonl"
    log_path.write_text("\n".join(json.dumps(r) for r in log) + "\n", encoding="utf-8")
    return str(events_path), log_path


def test_required_lists_follows_the_formula() -> None:
    """Halving the margin quadruples the lists; a design effect multiplies them."""
    base = required_lists(0.35, 0.02, 0.5, 1.0)
    assert base == math.ceil((1.959964 + 0.841621) ** 2 * 0.35 * 0.65 * 4 / 0.02**2)
    assert required_lists(0.35, 0.01, 0.5, 1.0) == pytest.approx(4 * base, rel=0.001)
    assert required_lists(0.35, 0.02, 0.5, 2.0) == pytest.approx(2 * base, rel=0.001)
    assert required_lists(0.35, 0.02, 0.1, 1.0) > base


def test_sample_ratio_check_flags_a_split_that_misses_the_share() -> None:
    """A 50/50 split fits 0.5 and not 0.1."""
    assert srm_p_value(500, 500, 0.5) == pytest.approx(1.0)
    assert srm_p_value(500, 500, 0.1) < 1e-6
    assert srm_p_value(0, 0, 0.1) == 1.0


def test_decide_follows_the_plan() -> None:
    """Invalid before anything else, then waiting, then promote or stop by the margin."""
    plan = Plan("exp", 0.5, "list_click_rate", 0.01, 100)
    ok = {"value": 0.0, "low": -0.005, "high": 0.005}
    assert decide(plan, 1e-5, 1_000, ok)[0] == "invalid"
    assert decide(plan, 0.5, 50, ok)[0] == "waiting"
    assert decide(plan, 0.5, 1_000, ok)[0] == "promote"
    assert decide(plan, 0.5, 1_000, {"value": 0.0, "low": -0.02, "high": 0.02})[0] == "stop"
    assert "better" in decide(plan, 0.5, 1_000, {"value": 0.1, "low": 0.05, "high": 0.15})[1]


def test_analysis_promotes_a_better_candidate_and_stops_a_worse_one(tmp_path: Path) -> None:
    """Rates per arm come from the experiment's lists; the decision follows the plan."""
    plan = Plan("exp", 0.5, "list_click_rate", 0.05, 300)
    events, log = _experiment(tmp_path, candidate_clicks=True)
    result = analyse(events, read_serve_log([log]), plan, WINDOWS)
    assert result["arms"][CONTROL]["versions"] == ["v1"]
    assert result["arms"][CANDIDATE]["list_click_rate"]["value"] == 1.0
    assert result["arms"][CONTROL]["list_click_rate"]["value"] == pytest.approx(0.5, abs=0.08)
    assert result["closed_lists"] == 400
    assert result["decision"] == "promote" and "better" in result["reason"]
    events, log = _experiment(tmp_path, candidate_clicks=False)
    assert analyse(events, read_serve_log([log]), plan, WINDOWS)["decision"] == "stop"
    skewed = Plan("exp", 0.1, "list_click_rate", 0.05, 300)
    assert analyse(events, read_serve_log([log]), skewed, WINDOWS)["decision"] == "invalid"


def test_plans_load_with_their_hash(tmp_path: Path) -> None:
    """A plan file loads into a ``Plan`` with the SHA-256 of its bytes; bad plans raise."""
    path = tmp_path / "plan.json"
    path.write_text(
        json.dumps(
            {
                "experiment": "exp",
                "share": 0.1,
                "metric": "list_click_rate",
                "margin": 0.01,
                "min_lists": 10,
            }
        ),
        encoding="utf-8",
    )
    plan, sha = load_plan(path)
    assert plan.share == 0.1 and len(sha) == 64
    with pytest.raises(ValueError):
        Plan("exp", 0.1, "revenue", 0.01, 10)
