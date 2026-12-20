"""Promotion job: analyse the running canary against its plan and act on the decision.

    python -m ranker.offline.promote --plan plans/ranker-7.json --serve-log logs/api.jsonl
    python -m ranker.offline.promote --plan plans/ranker-7.json --serve-log ... --apply

Meant to run on a schedule. It refuses to judge a canary whose name or share differs
from the plan's. A ``promote`` decision promotes the canary and ``stop`` stops it, both
only with ``--apply``; without it the job reports what it would do. ``waiting`` and
``invalid`` change nothing. Every run appends one JSON line to the decision log,
with the plan's SHA-256, the decision, its bounds and the action taken.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ranker.common.canary import CanarySpec
from ranker.common.config import Settings
from ranker.offline.abtest import Plan, analyse, load_plan
from ranker.offline.outcomes import Windows, read_serve_log
from ranker.offline.store import OfflineStore
from ranker.sync.bucket import Bucket, SyncSettings
from ranker.sync.canary import BucketTarget, LocalTarget, Target, promote


def mismatch(plan: Plan, spec: CanarySpec | None) -> str | None:
    """Why the running canary cannot be judged by ``plan``; ``None`` if it can."""
    if spec is None:
        return "no canary is running"
    if spec.name != plan.experiment:
        return f"the running canary is {spec.name!r}, the plan is for {plan.experiment!r}"
    if not math.isclose(spec.share, plan.share):
        return f"the canary serves {spec.share:g} of users, the plan expects {plan.share:g}"
    return None


def act(target: Target, decision: str, apply: bool) -> str:
    """Carry out ``decision`` on the canary if ``apply``; the action taken or proposed."""
    if decision not in ("promote", "stop"):
        return "none"
    if not apply:
        return f"would {decision}"
    if decision == "promote":
        promote(target)
        return "promoted"
    target.remove()
    return "stopped"


def record(path: Path, entry: dict[str, Any]) -> None:
    """Append ``entry`` to the decision log at ``path``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, sort_keys=True) + "\n")


def run(
    plan: Plan,
    plan_sha: str,
    target: Target,
    judge: Callable[[Plan], dict[str, Any]],
    apply: bool,
) -> dict[str, Any]:
    """Check the canary against the plan, judge it with ``judge(plan)`` and act; the
    decision record."""
    entry: dict[str, Any] = {
        "at": datetime.now(UTC).isoformat(),
        "experiment": plan.experiment,
        "plan_sha256": plan_sha,
    }
    problem = mismatch(plan, target.read())
    if problem is not None:
        return {**entry, "decision": "refused", "reason": problem, "action": "none"}
    result = judge(plan)
    return {
        **entry,
        "decision": result["decision"],
        "reason": result["reason"],
        "closed_lists": result["closed_lists"],
        "difference": result["difference"],
        "bounds": result["bounds"],
        "sample_ratio_p": result["sample_ratio_p"],
        "action": act(target, result["decision"], apply),
    }


def main(argv: list[str] | None = None) -> None:
    """CLI entry point; exits 2 if the canary does not match the plan."""
    cfg = Settings()
    parser = argparse.ArgumentParser(prog="python -m ranker.offline.promote")
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--events", default=OfflineStore(cfg.offline_root).glob)
    parser.add_argument("--serve-log", type=Path, nargs="+", required=True)
    parser.add_argument("--click-window", type=float, default=cfg.outcome_click_window_s)
    parser.add_argument("--conversion-window", type=float, default=cfg.outcome_conversion_window_s)
    parser.add_argument("--local", action="store_true", help="the canary on local disk")
    parser.add_argument("--apply", action="store_true", help="promote or stop for real")
    parser.add_argument("--log", type=Path, default=Path("logs/decisions.jsonl"))
    args = parser.parse_args(argv)
    plan, sha = load_plan(args.plan)
    target: Target = (
        LocalTarget(cfg) if args.local else BucketTarget(Bucket.from_settings(SyncSettings()))
    )
    windows = Windows(args.click_window, args.conversion_window)
    entry = run(
        plan,
        sha,
        target,
        lambda p: analyse(args.events, read_serve_log(args.serve_log), p, windows),
        args.apply,
    )
    record(args.log, entry)
    print(f"{entry['experiment']}: {entry['decision']} ({entry['reason']}); {entry['action']}")
    if entry["decision"] == "refused":
        sys.exit(2)


if __name__ == "__main__":
    main()
