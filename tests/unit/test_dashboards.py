"""Tests for the Grafana dashboards: up to date, consistent, and querying exported metrics."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import yaml

from helpers import exported_series

ROOT = Path(__file__).parents[2]


def _load_builder() -> ModuleType:
    """The dashboard builder script, loaded as a module."""
    spec = importlib.util.spec_from_file_location(
        "build_dashboards", ROOT / "scripts" / "build_dashboards.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


BUILDER = _load_builder()


def _boards() -> list[dict[str, Any]]:
    """Every committed dashboard."""
    folder = ROOT / "deploy" / "grafana" / "dashboards"
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("*.json"))]


def test_committed_dashboards_match_the_builder() -> None:
    """The JSON files are exactly what scripts/build_dashboards.py writes."""
    folder = ROOT / "deploy" / "grafana" / "dashboards"
    rendered = BUILDER.render()
    assert sorted(rendered) == sorted(p.name for p in folder.glob("*.json"))
    for name, text in rendered.items():
        assert (folder / name).read_text(encoding="utf-8") == text, name


def test_queries_only_use_exported_metrics() -> None:
    """Every ``ranker_*`` series a panel queries, outside label values, is exported."""
    exported = exported_series()
    exprs = [t["expr"] for b in _boards() for p in b["panels"] for t in p["targets"]]
    used = {n for e in exprs for n in re.findall(r"ranker_[a-z_]+", re.sub(r'"[^"]*"', "", e))}
    assert used and used <= exported, used - exported


def test_panels_use_the_provisioned_data_source() -> None:
    """Every panel and query points at the data source uid Grafana is provisioned with."""
    provisioning = ROOT / "deploy" / "grafana" / "provisioning" / "datasources" / "prometheus.yml"
    uid = yaml.safe_load(provisioning.read_text(encoding="utf-8"))["datasources"][0]["uid"]
    for board in _boards():
        for panel in board["panels"]:
            assert panel["datasource"]["uid"] == uid
            assert all(t["datasource"]["uid"] == uid for t in panel["targets"])


def test_layout_has_unique_ids_and_no_overlaps() -> None:
    """Dashboard uids are unique; within a dashboard, panel ids are unique and panels fit
    the 24-column grid without overlapping."""
    boards = _boards()
    assert len({b["uid"] for b in boards}) == len(boards)
    for board in boards:
        panels = board["panels"]
        assert len({p["id"] for p in panels}) == len(panels)
        cells: set[tuple[int, int]] = set()
        for panel in panels:
            g = panel["gridPos"]
            assert g["x"] + g["w"] <= 24
            area = {
                (x, y)
                for x in range(g["x"], g["x"] + g["w"])
                for y in range(g["y"], g["y"] + g["h"])
            }
            assert not area & cells, panel["title"]
            cells |= area


def test_every_query_becomes_a_recording_rule_for_promtool() -> None:
    """The rules export holds one rule per query, with Grafana variables filled in."""
    rules = yaml.safe_load(BUILDER.as_rules(BUILDER.render()))
    exprs = [r["expr"] for g in rules["groups"] for r in g["rules"]]
    total = sum(len(p["targets"]) for b in _boards() for p in b["panels"])
    assert len(exprs) == total
    assert not any("$__" in e for e in exprs)
