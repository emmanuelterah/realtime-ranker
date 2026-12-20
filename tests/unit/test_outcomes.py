"""Tests for the outcome report and the outcome simulator."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from helpers import impression, load_script, outcome
from ranker.offline.outcomes import Windows, ratio, read_serve_log, report, summary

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


def test_ratio_clusters_by_user() -> None:
    """The interval widens when one user's lists move together."""
    one_each = ratio(np.array([1.0, 0.0, 1.0, 0.0]), np.array([1.0, 1.0, 1.0, 1.0]))
    clustered = ratio(np.array([2.0, 0.0]), np.array([2.0, 2.0]))
    assert one_each.value == clustered.value == 0.5
    assert clustered.se > one_each.se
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
