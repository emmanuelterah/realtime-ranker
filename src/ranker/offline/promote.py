"""Promotion job: analyse the running canary against its plan and act on the decision.

    python -m ranker.offline.promote --plan plans/ranker-7.json --serve-log logs/api.jsonl
    python -m ranker.offline.promote --plan plans/ranker-7.json --serve-log ... --apply
    python -m ranker.offline.promote --plan /plans/plan.json --serve-log /work/serve \
        --events '/work/offline/events/dt=*/*.parquet' --apply --log-to-bucket

Meant to run on a schedule. It refuses to judge an experiment that is not running, or
whose share or control share differs from the plan's. A ``promote`` decision promotes the
experiment and ``stop`` stops it, both only with ``--apply``; without it the job reports
what it would do. An experiment that sets parameters is never promoted by the job; it
reports the settings to change instead. ``waiting`` and
``invalid`` change nothing. Every run appends one JSON line to the decision log,
with the plan's SHA-256, the decision, its bounds and the action taken; with
``--log-to-bucket`` the same record is also stored in the bucket. A ``--serve-log``
directory stands for every ``.jsonl`` and ``.jsonl.gz`` file under it.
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

from ranker.common.canary import CANDIDATE, CONTROL, CanaryError, CanarySpec, Experiments
from ranker.common.config import Settings
from ranker.offline.abtest import Plan, analyse, load_plan
from ranker.offline.outcomes import Windows, read_serve_log
from ranker.offline.store import OfflineStore
from ranker.sync.bucket import Bucket, SyncSettings
from ranker.sync.canary import BucketTarget, LocalTarget, Target, promote, stop


def mismatch(plan: Plan, spec: Experiments | None) -> str | None:
    """Why the running experiments cannot be judged by ``plan``; ``None`` if they can."""
    experiment = spec.get(plan.experiment) if spec is not None else None
    if spec is None or experiment is None:
        return f"experiment {plan.experiment!r} is not running"
    if not math.isclose(experiment.share, plan.share):
        return f"{experiment.name} serves {experiment.share:g}; the plan expects {plan.share:g}"
    control = spec.control_share(experiment.name)
    if not math.isclose(control, plan.control):
        return f"{experiment.name}'s control is {control:g}; the plan expects {plan.control:g}"
    return None


def analysis_mismatch(experiment: CanarySpec, result: dict[str, Any]) -> str | None:
    """Why the analysis cannot be attributed to ``experiment``; ``None`` if it can."""
    arms = result.get("arms")
    if not isinstance(arms, dict):
        return "analysis has no arm versions"
    candidate = arms.get(CANDIDATE, {}).get("versions", [])
    control = arms.get(CONTROL, {}).get("versions", [])
    if not isinstance(candidate, list) or not isinstance(control, list):
        return "analysis has malformed arm versions"
    if not candidate or not control:
        if result.get("decision") in ("promote", "stop"):
            return "analysis lacks served versions for both arms"
        return None
    pinned = experiment.versions.get("ranker") or experiment.versions.get("ranker_als")
    if pinned is not None:
        if candidate != [pinned]:
            return f"candidate arm served {candidate}; the experiment pins ranker {pinned}"
        if pinned in control:
            return f"control arm also served pinned ranker {pinned}"
    elif candidate != control:
        return f"candidate arm served {candidate}; control served {control}"
    return None


def act(target: Target, name: str, decision: str, apply: bool) -> str:
    """Carry out ``decision`` on experiment ``name`` if ``apply``; the action taken or
    proposed."""
    if decision not in ("promote", "stop"):
        return "none"
    if not apply:
        return f"would {decision}"
    if decision == "stop":
        stop(target, name)
        return "stopped"
    try:
        promote(target, name)
    except CanaryError as exc:
        return f"manual: {exc}"
    return "promoted"


def record(path: Path, entry: dict[str, Any]) -> None:
    """Append ``entry`` to the decision log at ``path``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, sort_keys=True) + "\n")


def decision_key(bucket: Bucket, entry: dict[str, Any]) -> str:
    """Where ``entry`` is stored in the bucket: one object per run, by experiment and time."""
    return f"{bucket.prefix}logs/decisions/{entry['experiment']}/{entry['at']}.json"


def serve_logs(paths: list[Path]) -> list[Path]:
    """``paths`` with each directory replaced by the ``.jsonl`` and ``.jsonl.gz`` files under
    it, in order."""
    files: list[Path] = []
    for path in paths:
        if path.is_dir():
            files += sorted(p for p in path.rglob("*") if p.name.endswith((".jsonl", ".jsonl.gz")))
        else:
            files.append(path)
    return files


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
    spec = target.read()
    problem = mismatch(plan, spec)
    if problem is not None:
        return {**entry, "decision": "refused", "reason": problem, "action": "none"}
    assert spec is not None
    experiment = spec.get(plan.experiment)
    assert experiment is not None
    result = judge(plan)
    problem = analysis_mismatch(experiment, result)
    if problem is not None:
        return {**entry, "decision": "refused", "reason": problem, "action": "none"}
    current = target.read()
    changed = mismatch(plan, current)
    if changed is not None:
        return {**entry, "decision": "refused", "reason": changed, "action": "none"}
    assert current is not None
    if current.get(plan.experiment) != experiment:
        return {
            **entry,
            "decision": "refused",
            "reason": "the experiment changed while it was being judged",
            "action": "none",
        }
    return {
        **entry,
        "decision": result["decision"],
        "reason": result["reason"],
        "closed_lists": result["closed_lists"],
        "difference": result["difference"],
        "bounds": result["bounds"],
        "sample_ratio_p": result["sample_ratio_p"],
        "action": act(target, plan.experiment, result["decision"], apply),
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
    parser.add_argument("--log-to-bucket", action="store_true", help="also store the record")
    args = parser.parse_args(argv)
    if args.local and args.log_to_bucket:
        parser.error("--log-to-bucket needs the bucket, not --local")
    plan, sha = load_plan(args.plan)
    bucket = None if args.local else Bucket.from_settings(SyncSettings())
    target: Target = LocalTarget(cfg) if bucket is None else BucketTarget(bucket)
    windows = Windows(args.click_window, args.conversion_window)
    entry = run(
        plan,
        sha,
        target,
        lambda p: analyse(args.events, read_serve_log(serve_logs(args.serve_log)), p, windows),
        args.apply,
    )
    record(args.log, entry)
    if args.log_to_bucket and bucket is not None:
        bucket.put(decision_key(bucket, entry), json.dumps(entry, sort_keys=True).encode())
    print(f"{entry['experiment']}: {entry['decision']} ({entry['reason']}); {entry['action']}")
    if entry["decision"] == "refused":
        sys.exit(2)


if __name__ == "__main__":
    main()
