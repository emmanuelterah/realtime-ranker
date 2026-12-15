"""PSI of the ranker's inputs and scores over time, with the online store healthy or stopped.

    python scripts/drift_replay.py --config configs/retailrocket/ranking.yaml

The ranker is fitted before the validation split, as an artifact built then would
be, and its drift reference comes from its calibration rows, as ``build_ranker``
stores it. Every later request with candidates (validation and test) is ranked
with features from an online store that is kept up to date, and again from
stores whose feature writer stopped ``--stop-days`` after the cutoff (0 is the
cutoff itself). PSI is computed over consecutive time windows of ranked requests
by the same ``DriftWindows`` the serving monitor uses, with request time as the
clock.

Alarm thresholds, fixed before the run: ``FACTOR`` times the highest PSI that a
stable feature (and, separately, the score) reaches in any healthy window that
ends before the test split. The test-split windows then measure false alarms.
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np

from ranker.data.catalog import load_categories
from ranker.offline.snapshot import resolve_snapshot, verify_snapshot
from ranker.ranking.drift import SCORE, ClosedWindow, DriftReference, DriftWindows, worst
from ranker.ranking.features import FEATURE_NAMES
from ranker.training.baselines import PopularityModel
from ranker.training.config import EvalConfig, add_override_argument, parse_assignments
from ranker.training.dataset import EvalRequest, build_dataset
from ranker.training.ranker import (
    CANDIDATE_SOURCES,
    FeatureSource,
    RankerModel,
    ReplayFeatures,
)

HOURS = (6, 24)
MAIN_HOURS = 24
FACTOR = 2.0
Rows = tuple[datetime, np.ndarray, np.ndarray]


def when(epoch: float) -> datetime:
    """UTC datetime of epoch seconds."""
    return datetime.fromtimestamp(epoch, UTC)


def window_json(window: ClosedWindow) -> dict[str, Any]:
    """JSON-safe form of a closed window."""
    return {
        "start": when(window.start).isoformat(),
        "end": when(window.end).isoformat(),
        "requests": window.requests,
        "psi": {k: round(v, 6) for k, v in window.psi.items()},
    }


@dataclass(frozen=True)
class Alarm:
    """Thresholds on the stable features and on the score."""

    feature: float
    score: float
    stable: tuple[str, ...]

    def features_over(self, window: ClosedWindow) -> int:
        """Number of stable features over the feature threshold in ``window``."""
        return sum(1 for n in self.stable if window.psi[n] > self.feature)

    def fires(self, window: ClosedWindow) -> bool:
        """True if a stable feature or the score is over its threshold in ``window``."""
        return self.features_over(window) > 0 or window.psi[SCORE] > self.score


@dataclass
class Scenario:
    """Closed windows of each length (hours) for one way of serving features, and the
    monitor's cost per observation."""

    name: str
    windows: dict[int, list[ClosedWindow]]
    observe_us: list[float]
    rows: int
    requests: int


def ranked_rows(
    model: RankerModel, requests: list[EvalRequest], source: FeatureSource
) -> Iterator[Rows]:
    """(time, feature rows, calibrated scores) of each request that has candidates."""
    assert model.trained is not None
    for req in requests:
        rows = model.candidate_rows(req, source)
        if rows is not None:
            _, x, raw = rows
            yield req.ts, x, model.trained.calibrator(raw)


def run(name: str, rows: Iterator[Rows], reference: DriftReference, min_requests: int) -> Scenario:
    """Closed windows of every length in ``HOURS`` over ``rows``; times each observation of
    the main length."""
    monitors = {h: DriftWindows(reference, h * 3600.0, min_requests) for h in HOURS}
    out: dict[int, list[ClosedWindow]] = {h: [] for h in HOURS}
    observe_us: list[float] = []
    total = requests = 0
    for ts, x, scores in rows:
        total += int(x.shape[0])
        requests += 1
        for hours, monitor in monitors.items():
            began = time.perf_counter()
            closed = monitor.observe(x, scores, ts.timestamp())
            if hours == MAIN_HOURS:
                observe_us.append((time.perf_counter() - began) * 1e6)
            if closed is not None:
                out[hours].append(closed)
    return Scenario(name, out, observe_us, total, requests)


def quantile(values: Sequence[float], q: float) -> float:
    """The ``q`` quantile of ``values`` (nearest rank); NaN for an empty sequence."""
    if not values:
        return math.nan
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, math.ceil(q * len(ordered)) - 1)]


def choose_alarm(healthy: Scenario, before: datetime, stable: tuple[str, ...]) -> Alarm:
    """``FACTOR`` times the highest stable-feature and score PSI over healthy main-length
    windows that end before ``before``."""
    windows = [w for w in healthy.windows[MAIN_HOURS] if when(w.end) < before]
    if not windows:
        raise SystemExit(f"no {MAIN_HOURS} h window ends before {before}")
    feature = max(worst(w.psi, stable)[1] for w in windows)
    score = max(w.psi[SCORE] for w in windows)
    return Alarm(FACTOR * feature, FACTOR * score, stable)


def trending_text(reference: DriftReference) -> str:
    """The trending features with their training-window PSI, or ``none``."""
    pairs = zip(FEATURE_NAMES, reference.trend, strict=True)
    return ", ".join(f"`{n}` ({v:.2f})" for n, v in pairs if n in reference.trending) or "none"


def summary_rows(healthy: Scenario, stable: tuple[str, ...]) -> list[str]:
    """Healthy-store PSI by window size: quantiles of each window's highest stable-feature
    PSI, and the highest score PSI."""
    lines = [
        "| Window (h) | Windows | Median requests | Highest stable-feature PSI: median "
        "| p95 | max (feature) | Score PSI max |",
        "|---:|---:|---:|---:|---:|---|---:|",
    ]
    for hours in HOURS:
        windows = healthy.windows[hours]
        if not windows:
            continue
        tops = [worst(w.psi, stable) for w in windows]
        values = [v for _, v in tops]
        top = max(tops, key=lambda t: t[1])
        size = statistics.median(w.requests for w in windows)
        lines.append(
            f"| {hours} | {len(windows)} | {size:,.0f} | {quantile(values, 0.5):.3f} "
            f"| {quantile(values, 0.95):.3f} | {top[1]:.3f} (`{top[0]}`) "
            f"| {max(w.psi[SCORE] for w in windows):.3f} |"
        )
    return lines


def feature_rows(scenarios: list[Scenario], reference: DriftReference) -> list[str]:
    """Per feature at the main window length: training trend, healthy median and max, and the
    max under each stopped store."""
    healthy, stopped = scenarios[0], scenarios[1:]
    lines = [
        "| Feature | Trend | Healthy median | Healthy max | "
        + " | ".join(f"{s.name} max" for s in stopped)
        + " |",
        "|---|---:|---:|---:|" + "---:|" * len(stopped),
    ]
    trends = dict(zip(FEATURE_NAMES, reference.trend, strict=True))
    for name in (*FEATURE_NAMES, SCORE):
        values = [w.psi[name] for w in healthy.windows[MAIN_HOURS]]
        cells = [
            f"{max((w.psi[name] for w in s.windows[MAIN_HOURS]), default=math.nan):.3f}"
            for s in stopped
        ]
        label = f"`{name}`" + (" (trending)" if name in reference.trending else "")
        trend = f"{trends[name]:.3f}" if name in trends else "–"
        lines.append(
            f"| {label} | {trend} | {quantile(values, 0.5):.3f} "
            f"| {max(values, default=math.nan):.3f} | " + " | ".join(cells) + " |"
        )
    return lines


def timeline_rows(scenario: Scenario, stop: datetime, alarm: Alarm) -> list[str]:
    """One row per main-length window after ``stop``: age, highest stable-feature PSI, stable
    features over the threshold, score PSI."""
    lines = [
        "| Window end | Days since stop | Highest stable-feature PSI | Features over "
        f"{alarm.feature:.3f} | Score PSI |",
        "|---|---:|---|---:|---:|",
    ]
    for w in scenario.windows[MAIN_HOURS]:
        name, value = worst(w.psi, alarm.stable)
        days = (when(w.end) - stop).total_seconds() / 86_400
        lines.append(
            f"| {when(w.end):%Y-%m-%d %H:%M} | {days:.1f} | {value:.3f} (`{name}`) "
            f"| {alarm.features_over(w)} | {w.psi[SCORE]:.3f} |"
        )
    return lines


def first_alarm(windows: list[ClosedWindow], stop: datetime, alarm: Alarm) -> dict[str, Any]:
    """The first window over a threshold: its end, hours after ``stop``, the highest stable
    feature and the score PSI; every value ``None`` if no window is."""
    for w in windows:
        if alarm.fires(w):
            name, value = worst(w.psi, alarm.stable)
            hours = (when(w.end) - stop).total_seconds() / 3600
            return {
                "end": when(w.end).isoformat(),
                "hours": hours,
                "feature": name,
                "psi": value,
                "score_psi": w.psi[SCORE],
            }
    return dict.fromkeys(("end", "hours", "feature", "psi", "score_psi"))


def first_score_alarm(windows: list[ClosedWindow], stop: datetime, alarm: Alarm) -> float | None:
    """Hours from ``stop`` to the end of the first window whose score PSI alone is over its
    threshold."""
    for w in windows:
        if w.psi[SCORE] > alarm.score:
            return (when(w.end) - stop).total_seconds() / 3600
    return None


def stopped_section(scenario: Scenario, stop: datetime, alarm: Alarm) -> list[str]:
    """Report lines for one stopped-writer scenario."""
    windows = scenario.windows[MAIN_HOURS]
    found = first_alarm(windows, stop, alarm)
    score_hours = first_score_alarm(windows, stop, alarm)
    lines = [f"## {scenario.name}: writer stopped {stop:%Y-%m-%d %H:%M}", ""]
    if found["hours"] is None:
        lines.append("- No window raises an alarm.")
    else:
        lines.append(
            f"- First alarm: the window ending {found['hours']:.1f} h after the stop "
            f"(`{found['feature']}` {found['psi']:.3f}, score {found['score_psi']:.3f})."
        )
    lines.append(
        "- The score alone first crosses its threshold "
        + (f"{score_hours:.1f} h after the stop." if score_hours is not None else "never.")
    )
    return [*lines, "", *timeline_rows(scenario, stop, alarm), ""]


def main(argv: list[str] | None = None) -> None:
    """CLI: fit the ranker before validation, replay later requests under each store
    scenario, write the report."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", choices=CANDIDATE_SOURCES, default="two_tower")
    parser.add_argument("--stop-days", type=float, nargs="+", default=[0.0, 10.0, 21.0])
    parser.add_argument("--min-requests", type=int, default=100)
    parser.add_argument("--root", type=Path, default=Path("data/retailrocket/offline"))
    parser.add_argument("--config", type=Path, default=Path("configs/retailrocket/ranking.yaml"))
    parser.add_argument("--catalog", type=Path, default=Path("data/retailrocket/catalog.json"))
    parser.add_argument("--out", type=Path, default=Path("reports/retailrocket/drift.md"))
    add_override_argument(parser)
    args = parser.parse_args(argv)

    cfg = EvalConfig.load(args.config).with_overrides(parse_assignments(args.set))
    if cfg.ranker.features != "point_in_time":
        raise SystemExit("the replay needs ranker.features: point_in_time")
    snapshot_dir = resolve_snapshot(args.root, None)
    verify_snapshot(snapshot_dir)
    dataset = build_dataset(snapshot_dir, cfg)
    model = RankerModel(
        cfg,
        dataset.catalog(),
        load_categories(args.catalog) or {},
        dataset,
        PopularityModel(cfg, use_context=True),
        candidate_source=args.source,
    )
    model.fit(dataset.fit_events(dataset.boundaries.val_start), dataset.boundaries.val_start)
    assert model.trained is not None and model.source is not None
    reference = model.trained.reference
    history_len = cfg.two_tower.history_len
    cutoff = dataset.boundaries.val_start
    requests = sorted(
        [*dataset.requests("val", history_len), *dataset.requests("test", history_len)],
        key=lambda r: (r.ts, r.request_id),
    )
    stream = dataset.replay_stream()

    scenarios = [
        run("Healthy", ranked_rows(model, requests, model.source), reference, args.min_requests)
    ]
    stops = [cutoff + timedelta(days=days) for days in args.stop_days]
    for days, stop in zip(args.stop_days, stops, strict=True):
        frozen = ReplayFeatures([e for e in stream if e["ts"] < stop], history_len)
        later = ranked_rows(model, [r for r in requests if r.ts >= stop], frozen)
        scenarios.append(run(f"Stopped day {days:g}", later, reference, args.min_requests))

    healthy = scenarios[0]
    alarm = choose_alarm(healthy, dataset.boundaries.test_start, reference.stable)
    test_windows = [
        w for w in healthy.windows[MAIN_HOURS] if when(w.start) >= dataset.boundaries.test_start
    ]
    false_alarms = sum(alarm.fires(w) for w in test_windows)
    lines = [
        f"# Drift on RetailRocket: ranker over {args.source} candidates",
        "",
        f"- Snapshot `{snapshot_dir.name}`, config `{cfg.hash}` (`{args.config.as_posix()}`)",
        f"- Ranker fitted before {cutoff.isoformat()}; reference from {reference.rows:,} "
        "calibration rows",
        f"- {len(requests):,} validation and test requests, {healthy.requests:,} ranked; "
        f"windows with fewer than {args.min_requests} requests are dropped",
        f"- Trending features (training-window PSI): {trending_text(reference)}",
        f"- Alarm thresholds ({FACTOR:g} × the healthy validation-period maximum): "
        f"stable feature {alarm.feature:.3f}, score {alarm.score:.3f}",
        f"- Healthy test-period windows raising an alarm: **{false_alarms} of "
        f"{len(test_windows)}**",
        "",
        "## Healthy store",
        "",
        *summary_rows(healthy, reference.stable),
        "",
        f"## Per feature, {MAIN_HOURS} h windows",
        "",
        *feature_rows(scenarios, reference),
        "",
    ]
    results: dict[str, Any] = {
        "alarm": {"feature": alarm.feature, "score": alarm.score, "factor": FACTOR},
        "trending": sorted(reference.trending),
        "false_alarms": false_alarms,
        "test_windows": len(test_windows),
        "scenarios": {},
    }
    for scenario, stop in zip(scenarios[1:], stops, strict=True):
        lines += stopped_section(scenario, stop, alarm)
        results["scenarios"][scenario.name] = {
            "stop": stop.isoformat(),
            "first_alarm": first_alarm(scenario.windows[MAIN_HOURS], stop, alarm),
        }
    lines += [
        "## Monitor cost",
        "",
        f"`DriftWindows.observe` per ranked request "
        f"({healthy.rows / max(1, healthy.requests):.0f} rows on average), one core: "
        f"p50 {quantile(healthy.observe_us, 0.5):.0f} µs, "
        f"p99 {quantile(healthy.observe_us, 0.99):.0f} µs, "
        f"max {max(healthy.observe_us, default=math.nan):,.0f} µs (a window closing) "
        f"over {healthy.requests:,} requests.",
        "",
    ]
    for scenario in scenarios:
        results["scenarios"].setdefault(scenario.name, {})["windows"] = {
            str(hours): [window_json(w) for w in ws] for hours, ws in scenario.windows.items()
        }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(lines), encoding="utf-8")
    args.out.with_suffix(".json").write_text(json.dumps(results, indent=1) + "\n", "utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
