"""Tests for the Prometheus alert rules: structure and metric names."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml
from prometheus_client import Counter, Gauge, Histogram

from ranker.common import metrics

RULES = Path(__file__).parents[2] / "deploy" / "prometheus"
SUFFIXES = {"counter": ("_total",), "histogram": ("_bucket", "_sum", "_count"), "gauge": ("",)}


def _rules() -> list[dict[str, Any]]:
    """Every alerting rule in ``alerts.yml``."""
    raw = yaml.safe_load((RULES / "alerts.yml").read_text(encoding="utf-8"))
    return [rule for group in raw["groups"] for rule in group["rules"]]


def _exported() -> set[str]:
    """Every series name the service's metrics export."""
    names = set()
    for value in vars(metrics).values():
        if isinstance(value, Counter | Gauge | Histogram):
            for family in value.describe():
                names.update(family.name + s for s in SUFFIXES[family.type])
    return names


def test_every_rule_has_a_severity_and_a_summary() -> None:
    """Each alert is named once and carries a severity label and a summary."""
    rules = _rules()
    assert len({r["alert"] for r in rules}) == len(rules)
    for rule in rules:
        assert rule["labels"]["severity"] in {"page", "warning"}
        assert rule["annotations"]["summary"]


def test_rules_only_reference_exported_metrics() -> None:
    """Every ``ranker_*`` series in an expression, outside label values, is exported."""
    exported = _exported()
    expressions = [re.sub(r'"[^"]*"', "", rule["expr"]) for rule in _rules()]
    used = {name for expr in expressions for name in re.findall(r"ranker_[a-z_]+", expr)}
    assert used and used <= exported, used - exported


def test_rule_tests_cover_only_existing_alerts() -> None:
    """``alerts_test.yml`` loads ``alerts.yml`` and tests only alerts defined there."""
    raw = yaml.safe_load((RULES / "alerts_test.yml").read_text(encoding="utf-8"))
    assert raw["rule_files"] == ["alerts.yml"]
    names = {r["alert"] for r in _rules()}
    tested = {t["alertname"] for case in raw["tests"] for t in case["alert_rule_test"]}
    assert tested <= names
