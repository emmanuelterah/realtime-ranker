"""Tests for the promotion job: plan checks, actions and the decision log."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ranker.common.canary import CanarySpec, read_spec, write_spec
from ranker.common.config import Settings
from ranker.offline.abtest import Plan
from ranker.offline.promote import mismatch, record, run
from ranker.sync.canary import LocalTarget

PLAN = Plan("exp", 0.2, "list_click_rate", 0.02, 100, "sequential", 1_000, 50.0)


def _target(tmp_path: Path, spec: CanarySpec | None) -> tuple[LocalTarget, Settings]:
    """A local canary target over ``tmp_path`` running ``spec``."""
    cfg = Settings(ranker_dir=tmp_path / "ranker", canary_path=tmp_path / "canary.json")
    cfg.ranker_dir.mkdir()
    (cfg.ranker_dir / "LATEST").write_text("ranker-1\n", encoding="utf-8")
    if spec is not None:
        write_spec(cfg.canary_path, spec)
    return LocalTarget(cfg), cfg


def _judge(decision: str) -> Any:
    """An analysis stand-in that returns ``decision``."""

    def judge(plan: Plan) -> dict[str, Any]:
        """A fixed result for ``plan``."""
        del plan
        return {
            "decision": decision,
            "reason": "test",
            "closed_lists": 500,
            "difference": {"value": 0.01},
            "bounds": {"low": -0.01, "high": 0.03},
            "sample_ratio_p": 0.5,
        }

    return judge


def test_a_canary_that_does_not_match_the_plan_is_refused() -> None:
    """No canary, another experiment or another share are refused."""
    assert mismatch(PLAN, None) == "no canary is running"
    assert "plan is for" in (mismatch(PLAN, CanarySpec("other", 0.2, {"ranker": "r"})) or "")
    assert "expects" in (mismatch(PLAN, CanarySpec("exp", 0.1, {"ranker": "r"})) or "")
    assert mismatch(PLAN, CanarySpec("exp", 0.2, {"ranker": "r"})) is None


def test_promote_is_proposed_without_apply_and_carried_out_with_it(tmp_path: Path) -> None:
    """A dry run changes nothing; with apply the pinned version becomes LATEST."""
    target, cfg = _target(tmp_path, CanarySpec("exp", 0.2, {"ranker": "ranker-2"}))
    dry = run(PLAN, "sha", target, _judge("promote"), apply=False)
    assert dry["action"] == "would promote" and read_spec(cfg.canary_path) is not None
    done = run(PLAN, "sha", target, _judge("promote"), apply=True)
    assert done["action"] == "promoted"
    assert (cfg.ranker_dir / "LATEST").read_text(encoding="utf-8").strip() == "ranker-2"
    assert read_spec(cfg.canary_path) is None


def test_stop_removes_the_canary_and_waiting_changes_nothing(tmp_path: Path) -> None:
    """Stop removes the spec and keeps LATEST; waiting and refusals leave everything."""
    target, cfg = _target(tmp_path, CanarySpec("exp", 0.2, {"ranker": "ranker-2"}))
    assert run(PLAN, "sha", target, _judge("waiting"), apply=True)["action"] == "none"
    assert run(PLAN, "sha", target, _judge("stop"), apply=True)["action"] == "stopped"
    assert read_spec(cfg.canary_path) is None
    assert (cfg.ranker_dir / "LATEST").read_text(encoding="utf-8").strip() == "ranker-1"
    refused = run(PLAN, "sha", target, _judge("promote"), apply=True)
    assert (refused["decision"], refused["action"]) == ("refused", "none")


def test_decisions_are_appended_to_the_log(tmp_path: Path) -> None:
    """Each record is one JSON line, appended."""
    path = tmp_path / "logs" / "decisions.jsonl"
    record(path, {"decision": "waiting"})
    record(path, {"decision": "promote"})
    lines = path.read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["decision"] for line in lines] == ["waiting", "promote"]
