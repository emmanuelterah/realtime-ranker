"""Static checks of the Kubernetes manifests: kustomization contents, container hardening,
feature-store settings and the wiring between its clients."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from ranker.common.config import Settings
from ranker.offline.abtest import Plan
from ranker.sync.bucket import SyncSettings

K8S = Path(__file__).parents[2] / "deploy" / "k8s"
FEATURES = K8S / "online-features"
KUSTOMIZATIONS = sorted(K8S.rglob("kustomization.yaml"))
WORKLOADS = {"Deployment", "StatefulSet", "CronJob"}
UNITS = {"": 1, "k": 1000, "m": 1000**2, "g": 1000**3, "kb": 1024, "mb": 1024**2, "gb": 1024**3}
QUANTITIES = {"Ki": 1024, "Mi": 1024**2, "Gi": 1024**3, "K": 1000, "M": 1000**2, "G": 1000**3}


def _docs(path: Path) -> list[dict[str, Any]]:
    """Every YAML document in ``path``."""
    return [d for d in yaml.safe_load_all(path.read_text(encoding="utf-8")) if d]


def _manifests() -> list[dict[str, Any]]:
    """Every manifest under ``deploy/k8s`` except kustomizations."""
    return [
        doc
        for path in sorted(K8S.rglob("*.yaml"))
        if path.name != "kustomization.yaml"
        for doc in _docs(path)
    ]


def _one(path: Path) -> dict[str, Any]:
    """The single document in ``path``."""
    (doc,) = _docs(path)
    return doc


def _pod(workload: dict[str, Any]) -> dict[str, Any]:
    """The pod spec of a Deployment, StatefulSet or CronJob."""
    spec = workload["spec"]
    if workload["kind"] == "CronJob":
        spec = spec["jobTemplate"]["spec"]
    pod: dict[str, Any] = spec["template"]["spec"]
    return pod


def _container(pod: dict[str, Any], name: str) -> dict[str, Any]:
    """The container or init container ``name`` of ``pod``."""
    (found,) = [c for c in pod.get("initContainers", []) + pod["containers"] if c["name"] == name]
    return found


def _flag(container: dict[str, Any], flag: str) -> str:
    """The value after ``flag`` in the container's command."""
    command: list[str] = container["command"]
    return command[command.index(flag) + 1]


def _redis_bytes(text: str) -> int:
    """A Redis memory size such as ``1gb`` or ``512mb`` in bytes."""
    match = re.fullmatch(r"(\d+)([a-z]*)", text.lower())
    assert match, text
    return int(match[1]) * UNITS[match[2]]


def _quantity_bytes(text: str) -> int:
    """A Kubernetes memory quantity such as ``2Gi`` in bytes."""
    match = re.fullmatch(r"(\d+)([A-Za-z]*)", text)
    assert match, text
    return int(match[1]) * QUANTITIES.get(match[2], 1)


def _redis_conf() -> dict[str, str]:
    """The feature store's redis.conf as directive -> value."""
    conf = _one(FEATURES / "redis-config.yaml")["data"]["redis.conf"]
    return dict(line.split(" ", 1) for line in conf.splitlines() if line.strip())


@pytest.mark.parametrize("kustomization", KUSTOMIZATIONS, ids=lambda p: p.parent.name)
def test_every_manifest_is_listed_in_its_kustomization(kustomization: Path) -> None:
    """Each kustomization lists exactly the manifests beside it, except example secrets."""
    spec = _one(kustomization)
    listed = {r for r in spec.get("resources", []) if not r.startswith("..")}
    listed |= {p["path"] for p in spec.get("patches", [])}
    present = {
        p.name
        for p in kustomization.parent.glob("*.yaml")
        if p.name != "kustomization.yaml" and ".example." not in p.name
    }
    assert listed == present


def test_every_container_is_locked_down_and_bounded() -> None:
    """Containers run as non-root with a read-only root, no privileges and resource limits."""
    workloads = [m for m in _manifests() if m["kind"] in WORKLOADS]
    bases = {
        w["metadata"]["name"]: _pod(w)
        for w in workloads
        if "selector" in w["spec"] or w["kind"] == "CronJob"
    }
    checked = 0
    for workload in workloads:
        pod = _pod(workload)
        pod_security = bases[workload["metadata"]["name"]].get("securityContext", {})
        for container in pod.get("initContainers", []) + pod["containers"]:
            if "image" not in container:
                continue
            security = container["securityContext"]
            non_root = pod_security.get("runAsNonRoot")
            assert non_root or security.get("runAsNonRoot"), container["name"]
            assert security["readOnlyRootFilesystem"] is True
            assert security["allowPrivilegeEscalation"] is False
            assert security["capabilities"]["drop"] == ["ALL"]
            assert {"cpu", "memory"} <= set(container["resources"]["limits"])
            checked += 1
    assert checked >= 5


def test_feature_store_never_evicts_and_leaves_room_for_a_rewrite() -> None:
    """Redis persists to an append-only file, never evicts, and its maxmemory is at most
    half the container limit."""
    conf = _redis_conf()
    assert conf["maxmemory-policy"] == "noeviction"
    assert conf["appendonly"] == "yes"
    assert conf["dir"] == "/data"
    (container,) = _pod(_one(FEATURES / "redis-statefulset.yaml"))["containers"]
    limit = _quantity_bytes(container["resources"]["limits"]["memory"])
    assert _redis_bytes(conf["maxmemory"]) <= limit // 2
    mounts = {m["name"]: m["mountPath"] for m in container["volumeMounts"]}
    assert mounts["data"] == "/data"


def test_feature_store_clients_reach_it() -> None:
    """The service selects the Redis pods, the example URL names the service, and the
    network policy admits the API and the writer."""
    statefulset = _one(FEATURES / "redis-statefulset.yaml")
    service = _one(FEATURES / "redis-service.yaml")
    labels = statefulset["spec"]["template"]["metadata"]["labels"]
    assert statefulset["spec"]["serviceName"] == service["metadata"]["name"]
    assert service["spec"]["selector"].items() <= labels.items()
    url = _one(FEATURES / "secret.example.yaml")["stringData"]["RANKER_FEATURES_REDIS_URL"]
    port = service["spec"]["ports"][0]["port"]
    assert f"@{service['metadata']['name']}.ranker.svc.cluster.local:{port}/" in url
    policy = _one(FEATURES / "network-policy.yaml")["spec"]
    assert policy["podSelector"]["matchLabels"].items() <= labels.items()
    admitted = [peer["podSelector"]["matchLabels"] for peer in policy["ingress"][0]["from"]]
    api = _one(K8S / "deployment.yaml")["spec"]["template"]["metadata"]["labels"]
    writer = _one(FEATURES / "writer-deployment.yaml")["spec"]["template"]["metadata"]["labels"]
    for pod_labels in (api, writer):
        assert any(peer.items() <= pod_labels.items() for peer in admitted)
    assert policy["ingress"][0]["ports"] == [{"port": port, "protocol": "TCP"}]


def test_settings_in_manifests_exist() -> None:
    """Every ``RANKER_*`` variable a manifest sets is a known setting."""
    known = {f"RANKER_{name.upper()}" for name in Settings.model_json_schema()["properties"]}
    known |= {
        f"RANKER_SYNC_{name.upper()}" for name in SyncSettings.model_json_schema()["properties"]
    }
    names: set[str] = set()
    for manifest in _manifests():
        if manifest["kind"] == "ConfigMap":
            names |= {k for k in manifest.get("data", {}) if k.startswith("RANKER_")}
        if manifest["kind"] in WORKLOADS:
            for container in _pod(manifest)["containers"]:
                names |= {e["name"] for e in container.get("env", [])}
    names = {n for n in names if n.startswith("RANKER_")}
    assert names and names <= known, names - known


def test_scheduled_promotion_reads_what_is_shipped() -> None:
    """The shippers' destinations are the CronJob's sources, every path the containers share
    is one volume, and sidecars outlive their pods' main containers."""
    promotion = K8S / "promotion"
    api = _pod(_one(promotion / "api-patch.yaml"))
    ingester_doc = _one(promotion / "ingester-deployment.yaml")
    ingester = _pod(ingester_doc)
    cron_doc = _one(promotion / "promotion-cronjob.yaml")
    cron = _pod(cron_doc)
    serve_ship, events_ship = _container(api, "ship-serve-log"), _container(ingester, "ship-events")
    api_env = {e["name"]: e["value"] for e in _container(api, "api")["env"]}
    assert api_env["RANKER_SERVE_LOG_DIR"] == _flag(serve_ship, "--dir")
    root = _one(promotion / "ingester-config.yaml")["data"]["RANKER_OFFLINE_ROOT"]
    assert _flag(events_ship, "--dir") == f"{root}/events"
    assert _flag(_container(cron, "pull-serve-log"), "--from") == _flag(serve_ship, "--to")
    pull_events = _container(cron, "pull-events")
    assert _flag(pull_events, "--from") == _flag(events_ship, "--to")
    promote = _container(cron, "promote")
    assert _flag(promote, "--serve-log") == _flag(_container(cron, "pull-serve-log"), "--dir")
    assert _flag(promote, "--events") == f"{_flag(pull_events, '--dir')}/dt=*/*.parquet"
    for pod, a, b in (
        (api, "api", "ship-serve-log"),
        (ingester, "ingester", "ship-events"),
        (cron, "promote", "pull-events"),
    ):
        mounts = [
            {(m["name"], m["mountPath"]) for m in _container(pod, n)["volumeMounts"]}
            for n in (a, b)
        ]
        assert mounts[0] & mounts[1] - {("tmp", "/tmp")}, (a, b)
    assert {serve_ship["restartPolicy"], events_ship["restartPolicy"]} == {"Always"}
    assert "--gzip" in serve_ship["command"] and "--gzip" not in events_ship["command"]
    ports = [9100, *(int(_flag(c, "--metrics-port")) for c in (serve_ship, events_ship))]
    assert len(set(ports)) == len(ports)
    assert cron_doc["spec"]["suspend"] is True
    assert cron_doc["spec"]["concurrencyPolicy"] == "Forbid"
    assert ingester_doc["spec"]["strategy"]["type"] == "Recreate"


def test_the_example_plan_is_a_valid_plan() -> None:
    """The plan in the example ConfigMap loads as a ``Plan``."""
    data = _one(K8S / "promotion" / "plan.example.yaml")["data"]["plan.json"]
    assert Plan(**json.loads(data)).experiment == "r7"


def test_the_writer_fills_from_where_the_ingester_ships() -> None:
    """The writer's bootstrap prefix is the ingester shipper's destination and the
    compactor's source, its compacted prefix is the compactor's output, its own settings
    override the shared ones, and the full overlay adds the patch after the components it
    patches."""
    writer = _container(_pod(_one(K8S / "features-from-bucket" / "writer-patch.yaml")), "writer")
    events_ship = _container(
        _pod(_one(K8S / "promotion" / "ingester-deployment.yaml")), "ship-events"
    )
    assert _flag(writer, "--bootstrap-bucket") == _flag(events_ship, "--to")
    compactor = _container(
        _pod(_one(K8S / "features-from-bucket" / "compact-cronjob.yaml")), "compact"
    )
    assert _flag(compactor, "--from") == _flag(events_ship, "--to")
    assert _flag(compactor, "--to") == _flag(writer, "--compacted")
    assert writer["command"][-1] == "kafka"
    maps = [e["configMapRef"]["name"] for e in writer["envFrom"] if "configMapRef" in e]
    assert maps == ["ranker-config", "feature-writer-config"]
    full = _one(K8S / "full" / "kustomization.yaml")
    assert full["components"] == [
        "../online-features",
        "../promotion",
        "../features-from-bucket",
    ]
