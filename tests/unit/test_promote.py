"""Tests for the promotion job: plan checks, actions and the decision log."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from ranker.common.canary import CanarySpec, Experiments, read_spec, write_spec
from ranker.common.config import Settings
from ranker.offline.abtest import Plan
from ranker.offline.promote import mismatch, record, run
from ranker.sync.canary import LocalTarget

PLAN = Plan("exp", 0.2, "list_click_rate", 0.02, 100, "sequential", 1_000, 50.0)


def _target(tmp_path: Path, spec: CanarySpec | None) -> tuple[LocalTarget, Settings]:
    """A local canary target over ``tmp_path`` running ``spec``."""
    cfg = Settings(ranker_dir=tmp_path / "ranker", canary_path=tmp_path / "canary.json")
    cfg.ranker_dir.mkdir(parents=True)
    (cfg.ranker_dir / "LATEST").write_text("ranker-1\n", encoding="utf-8")
    if spec is not None:
        write_spec(cfg.canary_path, Experiments((spec,)))
    return LocalTarget(cfg), cfg


def _judge(
    decision: str,
    candidate: tuple[str, ...] = ("ranker-2",),
    control: tuple[str, ...] = ("ranker-1",),
) -> Any:
    """An analysis stand-in that returns ``decision`` with the given arm versions."""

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
            "arms": {
                "candidate": {"versions": list(candidate)},
                "control": {"versions": list(control)},
            },
        }

    return judge


def test_a_canary_that_does_not_match_the_plan_is_refused() -> None:
    """No such experiment, another share or another control share are refused."""
    ranker = {"ranker": "r"}
    assert mismatch(PLAN, None) == "experiment 'exp' is not running"
    other = Experiments((CanarySpec("other", 0.2, ranker),))
    assert "not running" in (mismatch(PLAN, other) or "")
    assert "expects" in (mismatch(PLAN, Experiments((CanarySpec("exp", 0.1, ranker),))) or "")
    shared = Experiments(
        (CanarySpec("exp", 0.2, ranker), CanarySpec("exp2", 0.2, {"ranker": "q"}, layer="exp"))
    )
    assert "control" in (mismatch(PLAN, shared) or "")
    assert mismatch(replace(PLAN, control_share=0.6), shared) is None
    assert mismatch(PLAN, Experiments((CanarySpec("exp", 0.2, ranker),))) is None


def test_a_parameter_experiment_is_left_for_an_operator(tmp_path: Path) -> None:
    """A promote decision for an experiment that sets parameters changes nothing and says
    which setting to change."""
    target, cfg = _target(tmp_path, None)
    write_spec(
        cfg.canary_path, Experiments((CanarySpec("exp", 0.2, params={"category_decay": 0.6}),))
    )
    entry = run(
        PLAN,
        "sha",
        target,
        _judge("promote", candidate=("ranker-1",), control=("ranker-1",)),
        apply=True,
    )
    assert entry["action"].startswith("manual:") and "RANKER_CATEGORY_DECAY=0.6" in entry["action"]
    assert read_spec(cfg.canary_path) is not None


def test_analysis_versions_must_match_the_running_experiment(tmp_path: Path) -> None:
    """A log whose candidate arm served another version cannot promote the pinned one."""
    target, cfg = _target(tmp_path, CanarySpec("exp", 0.2, {"ranker": "ranker-2"}))
    wrong = run(PLAN, "sha", target, _judge("promote", candidate=("ranker-1",)), apply=True)
    assert wrong["decision"] == "refused" and "pins ranker ranker-2" in wrong["reason"]
    assert (cfg.ranker_dir / "LATEST").read_text(encoding="utf-8").strip() == "ranker-1"
    both = run(PLAN, "sha", target, _judge("promote", control=("ranker-2",)), apply=True)
    assert both["decision"] == "refused" and "control arm also served" in both["reason"]
    target, cfg = _target(
        tmp_path / "params",
        CanarySpec("exp", 0.2, params={"category_decay": 0.6}),
    )
    mixed = run(PLAN, "sha", target, _judge("promote"), apply=True)
    assert mixed["decision"] == "refused" and "control served" in mixed["reason"]


def test_an_experiment_changed_during_analysis_is_not_acted_on(tmp_path: Path) -> None:
    """Pins or parameters changed while judging refuse the action."""
    target, cfg = _target(tmp_path, CanarySpec("exp", 0.2, {"ranker": "ranker-2"}))
    result = _judge("promote")

    def judge(plan: Plan) -> dict[str, Any]:
        """Replace the experiment with another pin before returning the decision."""
        write_spec(
            cfg.canary_path,
            Experiments((CanarySpec("exp", 0.2, {"ranker": "ranker-3"}),)),
        )
        return result(plan)

    entry = run(PLAN, "sha", target, judge, apply=True)
    assert entry["decision"] == "refused" and "changed" in entry["reason"]
    assert (cfg.ranker_dir / "LATEST").read_text(encoding="utf-8").strip() == "ranker-1"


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
