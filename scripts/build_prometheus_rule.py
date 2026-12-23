"""Write deploy/k8s/monitoring/prometheus-rule.yaml from deploy/prometheus/alerts.yml.

python scripts/build_prometheus_rule.py            # write the file
python scripts/build_prometheus_rule.py --check    # fail if it is out of date
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[1]
ALERTS = ROOT / "deploy" / "prometheus" / "alerts.yml"
OUT = ROOT / "deploy" / "k8s" / "monitoring" / "prometheus-rule.yaml"
HEADER = (
    "# Generated from deploy/prometheus/alerts.yml by scripts/build_prometheus_rule.py;"
    " do not edit.\n"
)


def render(alerts: Path = ALERTS) -> str:
    """The PrometheusRule manifest holding the groups of ``alerts``."""
    groups = yaml.safe_load(alerts.read_text(encoding="utf-8"))["groups"]
    rule = {
        "apiVersion": "monitoring.coreos.com/v1",
        "kind": "PrometheusRule",
        "metadata": {"name": "ranker", "namespace": "ranker"},
        "spec": {"groups": groups},
    }
    return HEADER + yaml.safe_dump(rule, sort_keys=False, width=1000, allow_unicode=True)


def main(argv: list[str] | None = None) -> None:
    """CLI: write the manifest, or exit 1 if it differs from what would be written."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="fail if the file is stale")
    args = parser.parse_args(argv)
    text = render()
    if args.check:
        if not OUT.exists() or OUT.read_text(encoding="utf-8") != text:
            print(f"{OUT} is out of date: run python scripts/build_prometheus_rule.py")
            sys.exit(1)
        return
    OUT.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
