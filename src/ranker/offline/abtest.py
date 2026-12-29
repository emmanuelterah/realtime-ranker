"""A/B analysis of a canary against a plan written before it started.

    python -m ranker.offline.abtest plan ranker-7 --share 0.1 --baseline 0.35 \\
        --margin 0.01 --deff 2.6 --out plans/ranker-7.json
    python -m ranker.offline.abtest plan ranker-7 --sequential ...
    python -m ranker.offline.abtest analyse --plan plans/ranker-7.json --serve-log logs/api.jsonl

The plan fixes the experiment, the candidate's share, the primary metric, the margin
and the number of lists to wait for. Its SHA-256 is printed with every analysis, so a
plan changed after the data came in is visible. Lists come from the request log lines
of that experiment; outcomes are attributed as in ``ranker.offline.outcomes``. Users are
randomized by a hash, so the two arms have disjoint users and the interval of the
difference treats them as independent.

A fixed plan is judged once, at the planned sample size:

* ``invalid`` if the users per arm do not match the share (p < 0.001), whatever else;
* ``waiting`` until both arms together have ``min_lists`` lists with closed windows;
* ``promote`` if the lower end of the 95% interval of candidate - control is above
  -margin, so the candidate is not worse by the margin or more;
* ``stop`` otherwise.

A sequential plan may be judged at every look, using the confidence sequence of
``ranker.offline.sequential`` in place of the interval: after ``min_lists`` it promotes
as soon as the sequence's lower end is above -margin, stops as soon as its upper end
is below 0 (the candidate is worse), and stops at ``max_lists`` if neither happened.

The sample size for a non-inferiority margin m at power 1 - b with share s, baseline
rate p and design effect d (the variance inflation from users' repeated lists) is

    N = (z_0.975 + z_(1-b))**2 * p * (1 - p) * d * (1/s + 1/(1 - s)) / m**2
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from statistics import NormalDist
from typing import Any

import duckdb
import pyarrow as pa

from ranker.common.canary import CANDIDATE, CONTROL
from ranker.common.config import Settings
from ranker.offline.outcomes import (
    Z95,
    Rate,
    Windows,
    attribute,
    closed,
    difference,
    newest_event,
    rate_where,
    read_serve_log,
    sql_quote,
)
from ranker.offline.sequential import radius, sequential_size
from ranker.offline.store import OfflineStore

METRICS = {"list_click_rate": "clicked", "list_conversion_rate": "converted"}
SRM_P = 0.001
# A sequential plan's first decision waits for this fraction of its maximum (1/20).
FIRST_LOOK = 20


@dataclass(frozen=True)
class Plan:
    """What an experiment is judged on, fixed before it starts."""

    experiment: str
    share: float
    metric: str
    margin: float
    min_lists: int
    method: str = "fixed"
    max_lists: int = 0
    rho: float = 0.0
    # Share of users who are control; 0 means everyone not in the candidate arm.
    control_share: float = 0.0

    @property
    def control(self) -> float:
        """The share of users in the control arm."""
        return self.control_share or 1 - self.share

    def __post_init__(self) -> None:
        """Reject an unknown metric or method, a share outside (0, 1), a non-positive margin
        or size, or a sequential plan without its maximum and ``rho``."""
        if self.metric not in METRICS:
            raise ValueError(f"metric must be one of {sorted(METRICS)}")
        if self.method not in ("fixed", "sequential"):
            raise ValueError("method must be fixed or sequential")
        if not 0 < self.share < 1:
            raise ValueError("share must be in (0, 1)")
        if not 0 <= self.control_share < 1:
            raise ValueError("control_share must be in [0, 1)")
        if self.share + self.control > 1:
            raise ValueError("share and control share must be in (0, 1) together")
        if self.margin <= 0 or self.min_lists < 1:
            raise ValueError("margin and min_lists must be positive")
        if self.method == "sequential" and (self.max_lists < self.min_lists or self.rho <= 0):
            raise ValueError("a sequential plan needs max_lists >= min_lists and rho > 0")


def load_plan(path: Path) -> tuple[Plan, str]:
    """The plan at ``path`` and the SHA-256 of its bytes."""
    raw = path.read_bytes()
    return Plan(**json.loads(raw)), hashlib.sha256(raw).hexdigest()


def required_lists(
    baseline: float,
    margin: float,
    share: float,
    deff: float,
    power: float = 0.8,
    control: float | None = None,
) -> int:
    """Lists in both arms together for the margin at ``power`` (formula in the module doc,
    with 1 - s replaced by the control's share when it is smaller)."""
    z_power = NormalDist().inv_cdf(power)
    variance = baseline * (1 - baseline) * deff * arm_factor(share, control)
    return math.ceil((Z95 + z_power) ** 2 * variance / margin**2)


def arm_factor(share: float, control: float | None) -> float:
    """1/s + 1/c for lists counted over both arms: s and c as fractions of those arms."""
    control = 1 - share if control is None else control
    total = share + control
    return total / share + total / control


def srm_p_value(candidate: int, control: int, share: float, control_share: float = 0.0) -> float:
    """Chi-squared p-value (1 degree of freedom) that the users per arm fit the shares."""
    total = candidate + control
    if total == 0:
        return 1.0
    expected_share = share / (share + (control_share or 1 - share))
    expected = (total * expected_share, total * (1 - expected_share))
    chi2 = sum((o - e) ** 2 / e for o, e in zip((candidate, control), expected, strict=True))
    return math.erfc(math.sqrt(chi2 / 2))


def bounds(plan: Plan, value: float | None, se: float) -> tuple[float, float] | None:
    """The plan's bounds on candidate - control: the 95% interval for a fixed plan, the
    confidence sequence for a sequential one; ``None`` without an estimate. A zero
    standard error is a known difference, so its bounds are the estimate itself."""
    if value is None:
        return None
    if not se > 0:
        return value, value
    half = Z95 * se if plan.method == "fixed" else radius(se, plan.rho)
    return value - half, value + half


def decide(
    plan: Plan, srm_p: float, lists: int, limits: tuple[float, float] | None
) -> tuple[str, str]:
    """The planned decision and the reason for it, from the bounds on the difference."""
    if srm_p < SRM_P:
        return "invalid", f"users per arm do not match the {plan.share:.0%} share (p={srm_p:.2g})"
    if lists < plan.min_lists:
        return "waiting", f"{lists} of {plan.min_lists} planned lists have closed windows"
    if limits is None:
        return "waiting", "an arm has too few users for an estimate"
    return _judge(plan, lists, *limits)


def _judge(plan: Plan, lists: int, low: float, high: float) -> tuple[str, str]:
    """The decision once there is enough data, from the bounds ``low`` and ``high``."""
    if low > -plan.margin:
        better = " and better" if low > 0 else ""
        return "promote", f"the candidate is not worse by {plan.margin:g} or more{better}"
    if plan.method == "fixed":
        return "stop", f"the candidate may be worse by {plan.margin:g} or more"
    if high < 0:
        return "stop", "the candidate is worse"
    if lists >= plan.max_lists:
        return "stop", f"{plan.max_lists} lists without showing it is not worse by {plan.margin:g}"
    return "waiting", f"{lists} of at most {plan.max_lists} lists, no decision yet"


def _arms(
    con: duckdb.DuckDBPyConnection, plan: Plan, cut: str
) -> tuple[dict[str, dict[str, Any]], dict[str, Rate]]:
    """Users, lists, versions and the plan's rate for each arm of the experiment."""
    scope = f"list_extract(map_extract(arms, '{sql_quote(plan.experiment)}'), 1)"
    arms: dict[str, dict[str, Any]] = {}
    rates: dict[str, Rate] = {}
    for arm in (CONTROL, CANDIDATE):
        where = f"{scope} = '{arm}'"
        users, lists, versions = con.execute(
            f"SELECT count(DISTINCT user_id), count(*), list(DISTINCT version ORDER BY version) "
            f"FROM lists WHERE {where}"
        ).fetchone() or (0, 0, [])
        rates[arm] = rate_where(con, "lists", METRICS[plan.metric], f"{where} AND {cut}")
        arms[arm] = {
            "users": int(users),
            "lists": int(lists),
            "versions": list(versions or []),
            plan.metric: rates[arm].to_json(),
        }
    return arms, rates


def analyse(
    events: str,
    serve_log: pa.Table,
    plan: Plan,
    windows: Windows,
    con: duckdb.DuckDBPyConnection | None = None,
) -> dict[str, Any]:
    """Rates per arm, their difference, the sample-ratio check and the planned decision."""
    con = con or duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    attribute(con, events, serve_log, windows)
    click_cut, conversion_cut = closed(newest_event(con), windows)
    cut = click_cut if plan.metric == "list_click_rate" else conversion_cut
    arms, rates = _arms(con, plan, cut)
    diff = difference(rates[CANDIDATE], rates[CONTROL])
    control_value = rates[CONTROL].value
    relative = (
        None
        if diff["value"] is None or not control_value
        else round(diff["value"] / control_value, 6)
    )
    srm_p = srm_p_value(arms[CANDIDATE]["users"], arms[CONTROL]["users"], plan.share, plan.control)
    closed_lists = rates[CANDIDATE].denominator + rates[CONTROL].denominator
    enough = rates[CANDIDATE].low is not None and rates[CONTROL].low is not None
    se = math.hypot(rates[CANDIDATE].se, rates[CONTROL].se) if enough else 0.0
    limits = bounds(plan, diff["value"], se)
    decision, reason = decide(plan, srm_p, closed_lists, limits)
    return {
        "plan": asdict(plan),
        "arms": arms,
        "difference": {**diff, "relative": relative},
        "bounds": None
        if limits is None
        else {
            "kind": "interval" if plan.method == "fixed" else "confidence sequence",
            "low": round(limits[0], 6),
            "high": round(limits[1], 6),
        },
        "sample_ratio_p": round(srm_p, 6),
        "closed_lists": closed_lists,
        "decision": decision,
        "reason": reason,
    }


def make_plan(args: argparse.Namespace) -> Plan:
    """A fixed or sequential plan from the ``plan`` command's arguments."""
    sizing = (args.baseline, args.margin, args.share, args.deff, args.power, args.control_share)
    if not args.sequential:
        lists = required_lists(*sizing)
        return Plan(
            args.experiment,
            args.share,
            args.metric,
            args.margin,
            lists,
            control_share=args.control_share or 0.0,
        )
    max_lists, rho = sequential_size(*sizing)
    return Plan(
        args.experiment,
        args.share,
        args.metric,
        args.margin,
        min_lists=math.ceil(max_lists / FIRST_LOOK),
        method="sequential",
        max_lists=max_lists,
        rho=rho,
        control_share=args.control_share or 0.0,
    )


def _fmt(rate: dict[str, Any]) -> str:
    """A rate or difference as ``value [low, high]`` in percent."""
    if rate["value"] is None:
        return "n/a"
    if rate.get("low") is None:
        return f"{100 * rate['value']:.2f}%"
    return f"{100 * rate['value']:.2f}% [{100 * rate['low']:.2f}, {100 * rate['high']:.2f}]"


def main(argv: list[str] | None = None) -> None:
    """CLI entry point: ``plan`` writes a plan; ``analyse`` judges an experiment by one."""
    cfg = Settings()
    parser = argparse.ArgumentParser(prog="python -m ranker.offline.abtest")
    sub = parser.add_subparsers(dest="command", required=True)
    plan_cmd = sub.add_parser("plan", help="size an experiment and write its plan")
    plan_cmd.add_argument("experiment")
    plan_cmd.add_argument("--share", type=float, required=True)
    plan_cmd.add_argument(
        "--control-share",
        type=float,
        default=None,
        help="share of users in control when other experiments share the layer",
    )
    plan_cmd.add_argument("--baseline", type=float, required=True, help="control's metric")
    plan_cmd.add_argument("--margin", type=float, required=True, help="absolute, e.g. 0.01")
    plan_cmd.add_argument("--deff", type=float, default=1.0, help="design effect")
    plan_cmd.add_argument("--power", type=float, default=0.8)
    plan_cmd.add_argument("--metric", choices=sorted(METRICS), default="list_click_rate")
    plan_cmd.add_argument(
        "--sequential", action="store_true", help="decide at any look, up to a maximum"
    )
    plan_cmd.add_argument("--out", type=Path, required=True)
    run = sub.add_parser("analyse", help="analyse an experiment against its plan")
    run.add_argument("--plan", type=Path, required=True)
    run.add_argument("--events", default=OfflineStore(cfg.offline_root).glob)
    run.add_argument("--serve-log", type=Path, nargs="+", required=True)
    run.add_argument("--click-window", type=float, default=cfg.outcome_click_window_s)
    run.add_argument("--conversion-window", type=float, default=cfg.outcome_conversion_window_s)
    run.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    if args.command == "plan":
        plan = make_plan(args)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(asdict(plan), indent=2) + "\n", encoding="utf-8")
        if plan.method == "sequential":
            print(f"decide from {plan.min_lists} to at most {plan.max_lists} lists; ", end="")
        else:
            print(f"{plan.min_lists} lists in both arms; ", end="")
        print(f"plan written to {args.out}")
        return
    plan, sha = load_plan(args.plan)
    result = analyse(
        args.events,
        read_serve_log(args.serve_log),
        plan,
        Windows(args.click_window, args.conversion_window),
    )
    result["plan_sha256"] = sha
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"plan {args.plan} sha256 {sha[:12]}")
    for arm, row in result["arms"].items():
        print(
            f"{arm:<10} {row['users']:>7} users {row['lists']:>8} lists  {_fmt(row[plan.metric])}"
        )
    print(f"candidate - control: {_fmt(result['difference'])}")
    if result["bounds"] is not None and plan.method == "sequential":
        limits = result["bounds"]
        print(f"confidence sequence: [{100 * limits['low']:.2f}, {100 * limits['high']:.2f}]")
    print(f"sample ratio p = {result['sample_ratio_p']:.3g}")
    print(f"decision: {result['decision']} ({result['reason']})")


if __name__ == "__main__":
    main()
