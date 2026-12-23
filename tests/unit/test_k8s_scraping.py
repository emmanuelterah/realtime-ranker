"""Static checks that every metrics server in the Kubernetes manifests is scraped once,
by the plain Prometheus jobs and by the PodMonitor, and that the PrometheusRule is current."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from helpers import load_script
from ranker.sync.bucket import SyncSettings

ROOT = Path(__file__).parents[2]
K8S = ROOT / "deploy" / "k8s"
SCRAPE = ROOT / "deploy" / "prometheus" / "kubernetes.yml"
MONITORING = K8S / "monitoring"
WORKLOADS = {"Deployment", "StatefulSet"}
POD_IP = "10.0.0.7"
API_PORT = 8000


def _docs() -> list[dict[str, Any]]:
    """Every manifest under ``deploy/k8s`` except kustomizations."""
    return [
        doc
        for path in sorted(K8S.rglob("*.yaml"))
        if path.name != "kustomization.yaml"
        for doc in yaml.safe_load_all(path.read_text(encoding="utf-8"))
        if doc
    ]


def _config(name: str) -> dict[str, str]:
    """The data of the ConfigMap ``name``."""
    (found,) = [d for d in _docs() if d["kind"] == "ConfigMap" and d["metadata"]["name"] == name]
    data: dict[str, str] = found["data"]
    return data


def _pods() -> dict[str, dict[str, Any]]:
    """Each long-running pod by ``app`` label, with every patch merged into its containers."""
    apps: dict[str, str] = {}
    pods: dict[str, dict[str, Any]] = {}
    workloads = [d for d in _docs() if d["kind"] in WORKLOADS]
    for doc in workloads:
        labels = doc["metadata"].get("labels", {})
        if "app" in labels:
            apps[doc["metadata"]["name"]] = labels["app"]
            meta = doc["spec"]["template"].get("metadata", {})
            pods[labels["app"]] = {"annotations": meta.get("annotations", {}), "containers": {}}
    for doc in workloads:
        spec = doc["spec"]["template"]["spec"]
        containers = pods[apps[doc["metadata"]["name"]]]["containers"]
        for container in spec.get("initContainers", []) + spec.get("containers", []):
            merged = containers.setdefault(container["name"], {"ports": {}, "command": []})
            for port in container.get("ports", []):
                merged["ports"][port["containerPort"]] = port["name"]
            merged["command"] = container.get("command", merged["command"])
    return pods


def _listens(name: str, container: dict[str, Any]) -> int | None:
    """The port the container serves Prometheus metrics on, or None."""
    command: list[str] = container["command"]
    if "--metrics-port" in command:
        return int(command[command.index("--metrics-port") + 1])
    ports = {
        "api": API_PORT,
        "sync": SyncSettings().metrics_port,
        "writer": int(_config("feature-writer-config")["RANKER_FEATURES_METRICS_PORT"]),
        "ingester": int(_config("ingester-config")["RANKER_INGEST_METRICS_PORT"]),
    }
    return ports.get(name)


def _metrics_ports() -> set[tuple[str, int]]:
    """Every (app, port) a container serves metrics on."""
    found = set()
    for app, pod in _pods().items():
        for name, container in pod["containers"].items():
            port = _listens(name, container)
            if port is not None:
                found.add((app, port))
    return found


def _targets(app: str, pod: dict[str, Any]) -> list[dict[str, str]]:
    """The labels Prometheus's pod discovery gives each container port of ``pod``."""
    common = {"__meta_kubernetes_namespace": "ranker", "__meta_kubernetes_pod_name": f"{app}-0"}
    common["__meta_kubernetes_pod_ip"] = POD_IP
    for key, value in pod["annotations"].items():
        common["__meta_kubernetes_pod_annotation_" + re.sub(r"[^a-zA-Z0-9_]", "_", key)] = value
    targets = []
    for name, container in pod["containers"].items():
        base = common | {"__meta_kubernetes_pod_container_name": name}
        if not container["ports"]:
            targets.append(base | {"__address__": POD_IP})
        for number, port_name in container["ports"].items():
            targets.append(
                base
                | {
                    "__address__": f"{POD_IP}:{number}",
                    "__meta_kubernetes_pod_container_port_name": port_name,
                    "__meta_kubernetes_pod_container_port_number": str(number),
                }
            )
    return targets


def _relabel(labels: dict[str, str], rules: list[dict[str, Any]]) -> dict[str, str] | None:
    """``labels`` after Prometheus's ``keep`` and ``replace`` relabel rules, or None if dropped."""
    labels = dict(labels)
    for rule in rules:
        value = ";".join(labels.get(s, "") for s in rule.get("source_labels", []))
        match = re.fullmatch(rule.get("regex", "(.*)"), value)
        action = rule.get("action", "replace")
        if action == "keep":
            if not match:
                return None
        elif action == "replace":
            if match:
                replacement = re.sub(r"\$(\d+)", r"\\\1", rule.get("replacement", "$1"))
                labels[rule["target_label"]] = match.expand(replacement)
        else:
            raise AssertionError(f"unsupported relabel action {action}")
    labels.setdefault("__metrics_path__", "/metrics")
    return {k: v for k, v in labels.items() if not k.startswith("__meta_")}


def test_every_metrics_server_has_a_named_port() -> None:
    """Each container that serves metrics declares that port by name."""
    pods = _pods()
    for app, pod in pods.items():
        for name, container in pod["containers"].items():
            port = _listens(name, container)
            if port is not None:
                assert port in container["ports"], (app, name, port)
    assert ("ranker-api", SyncSettings().metrics_port) in _metrics_ports()
    assert {"ranker-api", "feature-writer", "ingester"} <= {app for app, _ in _metrics_ports()}


def test_plain_prometheus_scrapes_every_metrics_port_once() -> None:
    """The jobs in kubernetes.yml yield one /metrics target per metrics port and no other."""
    jobs = yaml.safe_load(SCRAPE.read_text(encoding="utf-8"))["scrape_configs"]
    scraped: list[tuple[str, int]] = []
    for job in jobs:
        for app, pod in _pods().items():
            kept = [_relabel(t, job["relabel_configs"]) for t in _targets(app, pod)]
            unique = {tuple(sorted(t.items())) for t in kept if t is not None}
            for target in map(dict, unique):
                assert target["__metrics_path__"] == "/metrics", target
                scraped.append((app, int(target["__address__"].rsplit(":", 1)[1])))
    assert sorted(scraped) == sorted(_metrics_ports())


def test_the_pod_monitor_covers_every_metrics_port() -> None:
    """The PodMonitor selects every pod with metrics and names exactly their metrics ports."""
    (monitor,) = yaml.safe_load_all((MONITORING / "pod-monitor.yaml").read_text(encoding="utf-8"))
    (selector,) = monitor["spec"]["selector"]["matchExpressions"]
    pods = _pods()
    names = {
        pods[app]["containers"][c]["ports"][port]
        for app, port in _metrics_ports()
        for c in pods[app]["containers"]
        if port in pods[app]["containers"][c]["ports"]
    }
    endpoints = monitor["spec"]["podMetricsEndpoints"]
    assert (selector["key"], selector["operator"]) == ("app", "In")
    assert set(selector["values"]) == {app for app, _ in _metrics_ports()}
    assert sorted(e["port"] for e in endpoints) == sorted(names)
    assert {e["path"] for e in endpoints} == {"/metrics"}


def test_the_prometheus_rule_holds_the_alert_rules() -> None:
    """prometheus-rule.yaml is exactly what scripts/build_prometheus_rule.py writes."""
    builder = load_script("build_prometheus_rule")
    text = (MONITORING / "prometheus-rule.yaml").read_text(encoding="utf-8")
    assert text == builder.render()
    alerts = yaml.safe_load((ROOT / "deploy" / "prometheus" / "alerts.yml").read_text("utf-8"))
    assert yaml.safe_load(text)["spec"]["groups"] == alerts["groups"]
