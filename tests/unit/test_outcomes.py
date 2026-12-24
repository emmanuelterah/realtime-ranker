"""Tests for outcome attribution: the online tracker, the offline report and their parity."""

from __future__ import annotations

import json
import random
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pytest
from prometheus_client import REGISTRY

from helpers import impression, load_script, outcome
from ranker.ingestion.features import FeatureWriter
from ranker.ingestion.outcome_tracker import OutcomeTracker
from ranker.ingestion.sources import FileSource
from ranker.ingestion.validate import Validator
from ranker.offline.outcomes import Windows, attribute, ratio, read_serve_log, report, summary
from ranker.online.store import MemoryFeatureStore

ROOT = Path(__file__).parents[2]
WINDOWS = Windows(click_s=1800, conversion_s=86400)


SIM = load_script("simulate_outcomes")


def imp(
    eid: str, user: str, item: str, ts: str, request: str, *, pos: int = 1, version: str = "v1"
) -> dict:
    """An impression served by ``version``."""
    return {**impression(eid, user, item, ts, request, pos), "model_version": version}


def served(request: str, version: str, items: list[str], bucket: str = "ranked") -> dict:
    """One ``recommend`` line of the API log."""
    return {
        "ts": "2026-05-01T10:00:00+00:00",
        "msg": "recommend",
        "request_id": request,
        "user_hash": "h",
        "model_version": version,
        "bucket": bucket,
        "fallback_reason": None,
        "items": [[item, 0.5] for item in items],
    }


def _jsonl(path: Path, rows: list[Any]) -> Path:
    """Write rows as JSON lines, strings as-is."""
    path.write_text(
        "\n".join(r if isinstance(r, str) else json.dumps(r) for r in rows) + "\n",
        encoding="utf-8",
    )
    return path


def test_tracker_credits_clicks_and_purchases_within_their_windows() -> None:
    """A view inside the click window and a purchase inside the conversion window count."""
    tracker = OutcomeTracker(60, 3600)
    tracker.observe_many(
        [
            imp("i1", "u1", "a", "2026-05-01T10:00:00Z", "r1", pos=1),
            imp("i2", "u1", "b", "2026-05-01T10:00:00Z", "r1", pos=2),
            outcome("o1", "view", "u1", "a", "2026-05-01T10:00:30Z"),
            outcome("o2", "view", "u1", "b", "2026-05-01T10:05:00Z"),
            outcome("o3", "transaction", "u1", "b", "2026-05-01T10:30:00Z"),
        ]
    )
    assert tracker.counts == Counter(
        {
            ("v1", "impression", "shown"): 2,
            ("v1", "list", "shown"): 1,
            ("v1", "impression", "clicked"): 1,
            ("v1", "list", "clicked"): 1,
            ("v1", "impression", "converted"): 1,
            ("v1", "list", "converted"): 1,
        }
    )


def test_tracker_credits_the_latest_impression_once() -> None:
    """A click counts for the newest impression of the item, and only once per impression."""
    tracker = OutcomeTracker(600, 600)
    tracker.observe_many(
        [
            imp("i1", "u1", "a", "2026-05-01T10:00:00Z", "r1", version="old"),
            imp("i2", "u1", "a", "2026-05-01T10:01:00Z", "r2", version="new"),
            outcome("o1", "view", "u1", "a", "2026-05-01T10:02:00Z"),
            outcome("o2", "add_to_cart", "u1", "a", "2026-05-01T10:03:00Z"),
        ]
    )
    assert tracker.counts[("new", "impression", "clicked")] == 1
    assert tracker.counts[("old", "impression", "clicked")] == 0


def test_a_tagged_interaction_counts_for_its_list_not_the_latest() -> None:
    """A view carrying an earlier list's request_id is credited to that list; a tag naming a
    list that did not show the item falls back to the latest impression."""
    before = {
        m: REGISTRY.get_sample_value("ranker_outcome_attribution_total", {"method": m}) or 0
        for m in ("list", "fallback")
    }
    tracker = OutcomeTracker(600, 600)
    tracker.observe_many(
        [
            imp("i1", "u1", "a", "2026-05-01T10:00:00Z", "r1", version="old"),
            imp("i2", "u1", "a", "2026-05-01T10:01:00Z", "r2", version="new"),
            {**outcome("o1", "view", "u1", "a", "2026-05-01T10:02:00Z"), "request_id": "r1"},
            imp("i3", "u2", "b", "2026-05-01T10:03:00Z", "r3", version="old"),
            {**outcome("o2", "view", "u2", "b", "2026-05-01T10:04:00Z"), "request_id": "r9"},
        ]
    )
    assert tracker.counts[("old", "list", "clicked")] == 2
    assert tracker.counts[("new", "list", "clicked")] == 0
    for method in ("list", "fallback"):
        after = REGISTRY.get_sample_value("ranker_outcome_attribution_total", {"method": method})
        assert (after or 0) - before[method] == 1


def test_report_credits_tagged_interactions_to_their_list(tmp_path: Path) -> None:
    """The offline report credits a tagged view to its list and counts how it credited."""
    events = _jsonl(
        tmp_path / "events.jsonl",
        [
            imp("i1", "u1", "a", "2026-05-01T10:00:00Z", "r1", version="old"),
            imp("i2", "u1", "a", "2026-05-01T10:01:00Z", "r2", version="new"),
            {**outcome("o1", "view", "u1", "a", "2026-05-01T10:02:00Z"), "request_id": "r1"},
            {**outcome("o2", "view", "u1", "a", "2026-05-01T10:03:00Z"), "request_id": "r9"},
            outcome("late", "view", "nobody", "z", "2026-05-03T00:00:00Z"),
        ],
    )
    result = report(str(events), read_serve_log([]), WINDOWS)
    rates = {v["model_version"]: v["list_click_rate"]["value"] for v in result["versions"]}
    assert rates == {"old": 1.0, "new": 1.0}
    quality = result["quality"]
    assert (quality["credited_by_list"], quality["tagged_credited_by_last_touch"]) == (1, 1)


def test_tracker_ignores_interactions_without_an_earlier_impression() -> None:
    """Views of items never shown, or shown only afterwards, are not credited."""
    tracker = OutcomeTracker(600, 600)
    tracker.observe_many(
        [
            outcome("o1", "view", "u1", "a", "2026-05-01T10:00:00Z"),
            imp("i1", "u1", "a", "2026-05-01T10:01:00Z", "r1"),
            outcome("o2", "view", "u2", "a", "2026-05-01T10:02:00Z"),
        ]
    )
    assert tracker.counts[("v1", "impression", "clicked")] == 0


def test_tracker_expires_impressions_past_the_longer_window() -> None:
    """Entries older than the longer window behind the newest event are dropped."""
    tracker = OutcomeTracker(60, 120)
    tracker.observe(imp("i1", "u1", "a", "2026-05-01T10:00:00Z", "r1"))
    tracker.observe(imp("i2", "u2", "a", "2026-05-01T10:03:00Z", "r2"))
    assert tracker.tracked == 1


def test_tracker_evicts_past_its_limit_and_caps_versions() -> None:
    """Past ``max_tracked`` the oldest entry goes; versions past the cap become ``other``."""
    before = REGISTRY.get_sample_value("ranker_outcome_evictions_total", {"unit": "impression"})
    tracker = OutcomeTracker(600, 600, max_tracked=1, max_versions=1)
    tracker.observe(imp("i1", "u1", "a", "2026-05-01T10:00:00Z", "r1", version="v1"))
    tracker.observe(imp("i2", "u1", "b", "2026-05-01T10:00:01Z", "r2", version="v2"))
    after = REGISTRY.get_sample_value("ranker_outcome_evictions_total", {"unit": "impression"})
    assert tracker.tracked == 1
    assert (after or 0) - (before or 0) == 1
    assert tracker.counts[("other", "impression", "shown")] == 1


def test_tracker_labels_impressions_without_a_version_unknown() -> None:
    """An impression with no model version is counted under ``unknown``."""
    tracker = OutcomeTracker(60, 60)
    tracker.observe(impression("i1", "u1", "a", "2026-05-01T10:00:00Z", "r1"))
    assert tracker.counts[("unknown", "list", "shown")] == 1


def test_tracker_rejects_negative_windows() -> None:
    """A negative window raises."""
    with pytest.raises(ValueError):
        OutcomeTracker(-1, 60)


def test_ratio_clusters_by_user() -> None:
    """The interval widens when one user's lists move together."""
    one_each = ratio(np.array([1.0, 0.0, 1.0, 0.0]), np.array([1.0, 1.0, 1.0, 1.0]))
    clustered = ratio(np.array([2.0, 0.0]), np.array([2.0, 2.0]))
    assert one_each.value == clustered.value == 0.5
    assert clustered.se > one_each.se
    assert clustered.design_effect is not None and one_each.design_effect is not None
    assert clustered.design_effect > one_each.design_effect
    assert ratio(np.zeros(0), np.zeros(0)).value is None
    single = ratio(np.array([1.0]), np.array([2.0]))
    assert single.value == 0.5 and single.low is None


def test_serve_log_keeps_only_recommend_lines(tmp_path: Path) -> None:
    """Non-JSON lines and other log messages are skipped."""
    path = _jsonl(
        tmp_path / "api.jsonl",
        ["uvicorn started", {"msg": "reload", "x": 1}, served("r1", "v1", ["a", "b"])],
    )
    table = read_serve_log([path])
    assert table.num_rows == 1
    assert table.column("served_items").to_pylist() == [["a", "b"]]


def test_report_rates_versions_and_quality(tmp_path: Path) -> None:
    """Rates per version from the request log, data-quality counts, and open windows left out."""
    events = _jsonl(
        tmp_path / "events.jsonl",
        [
            imp("i1", "u1", "a", "2026-05-01T10:00:00Z", "r1", pos=1),
            imp("i2", "u1", "b", "2026-05-01T10:00:00Z", "r1", pos=2),
            outcome("o1", "view", "u1", "b", "2026-05-01T10:01:00Z"),
            imp("i3", "u2", "c", "2026-05-01T11:00:00Z", "r2", pos=1, version="stale"),
            imp("i4", "u3", "d", "2026-05-02T12:00:00Z", "r3", pos=1, version="v2"),
            imp("i5", "u3", "e", "2026-05-02T12:00:00Z", "r3", pos=2, version="v2"),
            imp("i6", "u4", "f", "2026-05-03T13:00:00Z", "r4", pos=1, version="v2"),
        ],
    )
    log = read_serve_log(
        [
            _jsonl(
                tmp_path / "api.jsonl",
                [
                    served("r1", "v1", ["a", "b"]),
                    served("r2", "v1", ["x"], bucket="fallback"),
                    served("r3", "v2", ["d", "e"]),
                    served("r9", "v2", ["z"]),
                ],
            )
        ]
    )
    result = report(str(events), log, WINDOWS)
    assert result["quality"] == {
        "impressions": 6,
        "lists": 4,
        "lists_not_in_request_log": 1,
        "impressions_not_in_served_list": 1,
        "impressions_with_other_version": 1,
        "request_log_lists": 4,
        "request_log_lists_without_impressions": 1,
        "interactions": 1,
        "credited_by_list": 0,
        "credited_by_last_touch": 1,
        "tagged_credited_by_last_touch": 0,
    }
    by_version = {v["model_version"]: v for v in result["versions"]}
    assert [v["model_version"] for v in result["versions"]] == ["v1", "v2"]
    assert by_version["v1"]["list_click_rate"]["value"] == 0.5
    assert by_version["v1"]["by_bucket"]["fallback"]["value"] == 0.0
    # r4, the newest list, is inside its click window, so v2 has one closed list.
    assert by_version["v2"]["lists"] == 2
    assert by_version["v2"]["list_click_rate"]["denominator"] == 1
    assert result["changes"][0]["from"] == "v1" and result["changes"][0]["to"] == "v2"
    assert any("v1" in line for line in summary(result))


def test_simulator_plants_position_biased_click_rates() -> None:
    """Click probability is the planted rate over log2(position + 1)."""
    planted = SIM.Planted({"v1": 0.2}, 0.1, 0.0)
    assert planted.click_probability("v1", 1) == pytest.approx(0.2)
    assert planted.click_probability("v1", 3) == pytest.approx(0.1)
    assert planted.click_probability("other", 1) == pytest.approx(0.1)
    lists = [SIM.Served("r1", "u", "v1", ["a"], datetime(2026, 5, 1, tzinfo=UTC))]
    assert SIM.expected_list_click_rates(lists, planted) == {"v1": pytest.approx(0.2)}
    boosted = SIM.Planted({"v1": 0.2}, 0.1, 0.0, arm_effects={"div": 1.5})
    assert boosted.click_probability("v1", 1, {"div": "candidate"}) == pytest.approx(0.3)
    assert boosted.click_probability("v1", 1, {"div": "control"}) == pytest.approx(0.2)
    arms = [
        SIM.Served("r2", "u", "v1", ["a"], datetime(2026, 5, 1, tzinfo=UTC), {"div": "candidate"})
    ]
    assert SIM.expected_by_arm(arms, boosted) == {("div", "candidate"): pytest.approx(0.3)}


def _simulated(n_lists: int, seed: int) -> list[dict[str, Any]]:
    """Simulated events for lists from two versions over 20 users, time-ordered."""
    rng = random.Random(seed)
    start = datetime(2026, 5, 1, tzinfo=UTC)
    lists = [
        SIM.Served(
            f"r{i}",
            f"u{rng.randrange(20)}",
            "v1" if i < n_lists // 2 else "v2",
            [f"i{n}" for n in rng.sample(range(30), 5)],
            start + timedelta(minutes=i),
        )
        for i in range(n_lists)
    ]
    planted = SIM.Planted({"v1": 0.3, "v2": 0.5}, 0.1, 0.3, tag_share=0.5)
    events = list(SIM.simulate(lists, planted, rng))
    events.sort(key=lambda e: datetime.fromisoformat(e["ts"]))
    return events


def test_online_counts_match_the_offline_report(tmp_path: Path) -> None:
    """On an in-order stream the tracker's counts equal the offline attribution's."""
    events = _simulated(400, seed=3)
    tracker = OutcomeTracker(WINDOWS.click_s, WINDOWS.conversion_s)
    tracker.observe_many(events)
    path = _jsonl(tmp_path / "events.jsonl", events)
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    attribute(con, str(path), read_serve_log([]), WINDOWS)
    offline: Counter[tuple[str, str, str]] = Counter()
    for table, unit in (("impressions", "impression"), ("lists", "list")):
        rows = con.execute(
            f"SELECT version, count(*), sum(clicked::INT), sum(converted::INT) "
            f"FROM {table} GROUP BY version"
        ).fetchall()
        for version, shown, clicked, converted in rows:
            offline.update(
                {
                    (version, unit, "shown"): shown,
                    (version, unit, "clicked"): clicked,
                    (version, unit, "converted"): converted,
                }
            )
    assert +offline == +tracker.counts
    assert tracker.counts[("v2", "list", "clicked")] > tracker.counts[("v1", "list", "clicked")]


@pytest.mark.asyncio
async def test_writer_feeds_valid_events_to_the_tracker(tmp_path: Path) -> None:
    """The feature writer passes each valid event to the tracker and counts results."""

    class Store:
        """Minimal writer-facing store."""

        def __init__(self) -> None:
            """No reference instant yet."""
            self.ref: float | None = None
            self.memory: MemoryFeatureStore | None = None

        async def init_ref(self, default: Any) -> float:
            """Set the reference once."""
            self.memory = MemoryFeatureStore(default)
            self.ref = self.memory.ref
            return self.ref

        async def apply_many(self, events: Any) -> int:
            """Apply events; the number that were new."""
            assert self.memory is not None
            return self.memory.apply_all(events)

        async def heartbeat(self, at: float) -> None:
            """Ignore heartbeats."""
            del at

        async def memory_use(self) -> tuple[int, int]:
            """No memory in use and no limit."""
            return 0, 0

        async def primaries(self) -> frozenset[str]:
            """One primary that never changes."""
            return frozenset({"r1"})

    rejected = REGISTRY.get_sample_value(
        "ranker_feature_writer_events_total", {"result": "rejected"}
    )
    path = _jsonl(
        tmp_path / "events.jsonl",
        [
            imp("i1", "u1", "a", "2026-05-01T10:00:00Z", "r1"),
            outcome("o1", "view", "u1", "a", "2026-05-01T10:00:10Z"),
            "{broken",
        ],
    )
    tracker = OutcomeTracker(60, 60)
    writer = FeatureWriter(FileSource(path), Store(), Validator(), tracker=tracker)  # type: ignore[arg-type]
    await writer.run()
    assert tracker.counts[("v1", "list", "clicked")] == 1
    after = REGISTRY.get_sample_value("ranker_feature_writer_events_total", {"result": "rejected"})
    assert (after or 0) - (rejected or 0) == 1
