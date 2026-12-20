"""Tests for canaries: specs, user assignment, serving two arms, and the operator CLI."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY

from helpers import PipelineHolder, publish_ranker
from ranker.common.canary import (
    CANDIDATE,
    CONTROL,
    CanaryError,
    CanarySpec,
    arm_of,
    bucket_of,
    read_spec,
    write_spec,
)
from ranker.common.config import Settings
from ranker.serving.app import build_pipeline, create_app, promoted
from ranker.serving.canary import Canary, CanaryController
from ranker.serving.reload import versions
from ranker.sync.canary import LocalTarget, promote, start


@pytest.fixture(name="cfg")
def fixture_cfg(
    settings: Settings, retrieval_dir: Path, ranker_dir: Path, tmp_path: Path
) -> Settings:
    """Settings over a writable ranker root, with a canary spec path in ``tmp_path``."""
    ranker = tmp_path / "ranker"
    shutil.copytree(ranker_dir, ranker)
    return settings.model_copy(
        update={
            "retrieval_dir": retrieval_dir,
            "ranker_dir": ranker,
            "canary_path": tmp_path / "canary.json",
            "request_timeout_ms": 60_000,
        }
    )


def _stage(root: Path, version: str) -> None:
    """Add ``version`` under ``root`` without moving ``LATEST``."""
    current = (root / "LATEST").read_text(encoding="utf-8")
    publish_ranker(root, version)
    (root / "LATEST").write_text(current, encoding="utf-8")


class _Installed:
    """Records the canary the controller installs."""

    def __init__(self) -> None:
        """No canary yet."""
        self.canary: Canary | None = None

    def install(self, canary: Canary | None) -> None:
        """Keep ``canary``."""
        self.canary = canary


def _controller(cfg: Settings) -> tuple[CanaryController, _Installed]:
    """A controller over ``cfg`` and what it installs."""
    holder = PipelineHolder(build_pipeline(cfg))
    installed = _Installed()
    controller = CanaryController(
        cfg.canary_path,
        lambda pins: build_pipeline(cfg, pins),
        lambda: holder.pipeline,
        installed.install,
        interval_s=1,
        promoted=lambda spec: promoted(cfg, spec),
    )
    return controller, installed


def test_specs_reject_bad_names_shares_and_pins() -> None:
    """A spec needs a plain name, a share in (0, 1) and known pinned kinds."""
    CanarySpec("ranker-7", 0.1, {"ranker": "ranker-7"})
    for name, share, pins in (
        ("bad name", 0.1, {"ranker": "r"}),
        ("x", 0.0, {"ranker": "r"}),
        ("x", 1.0, {"ranker": "r"}),
        ("x", 0.1, {}),
        ("x", 0.1, {"popularity": "p"}),
        ("x", 0.1, {"ranker": "../escape"}),
    ):
        with pytest.raises(CanaryError):
            CanarySpec(name, share, pins)
    with pytest.raises(CanaryError):
        CanarySpec.from_json({"name": "x", "versions": {"ranker": "r"}})
    with pytest.raises(CanaryError):
        CanarySpec.from_json([1])


def test_specs_round_trip_through_a_file(tmp_path: Path) -> None:
    """A written spec reads back equal; no file reads as ``None``; bad JSON raises."""
    path = tmp_path / "canary.json"
    assert read_spec(path) is None
    spec = CanarySpec("exp", 0.25, {"ranker": "ranker-7", "retrieval": "tt-3"})
    write_spec(path, spec)
    assert read_spec(path) == spec
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(CanaryError):
        read_spec(path)


def test_assignment_is_stable_proportional_and_reshuffled_per_experiment() -> None:
    """Arms depend only on experiment and user, match the share, and differ by experiment."""
    assert bucket_of("exp", "u1") == pytest.approx(0.92454668, abs=1e-8)
    users = [f"u{i}" for i in range(20_000)]
    first = {u for u in users if arm_of("exp-a", 0.2, u) == CANDIDATE}
    second = {u for u in users if arm_of("exp-b", 0.2, u) == CANDIDATE}
    assert abs(len(first) / len(users) - 0.2) < 0.01
    assert abs(len(first & second) / len(users) - 0.04) < 0.005
    assert all(arm_of("exp-a", 0.2, u) == CONTROL for u in users if u not in first)


@pytest.mark.asyncio
async def test_controller_starts_updates_and_stops_the_canary(cfg: Settings) -> None:
    """A settled spec starts the canary with its pinned version; removing it stops it."""
    _stage(cfg.ranker_dir, "ranker-test-7")
    controller, installed = _controller(cfg)
    assert await controller.check() == "idle"
    write_spec(cfg.canary_path, CanarySpec("exp", 0.3, {"ranker": "ranker-test-7"}))
    assert await controller.check() == "pending"
    assert await controller.check() == "started"
    assert installed.canary is not None
    assert versions(installed.canary.pipeline)["ranker"] == "ranker-test-7"
    labels = {"experiment": "exp", "component": "ranker", "version": "ranker-test-7"}
    assert REGISTRY.get_sample_value("ranker_canary_info", labels) == 0.3
    write_spec(cfg.canary_path, CanarySpec("exp", 0.5, {"ranker": "ranker-test-7"}))
    await controller.check()
    assert await controller.check() == "updated"
    cfg.canary_path.unlink()
    await controller.check()
    assert await controller.check() == "stopped"
    assert installed.canary is None
    assert REGISTRY.get_sample_value("ranker_canary_info", labels) is None


def test_controller_refuses_missing_identical_and_malformed_candidates(cfg: Settings) -> None:
    """An absent version, the control's own versions, or a bad spec serve no canary."""
    controller, installed = _controller(cfg)
    write_spec(cfg.canary_path, CanarySpec("exp", 0.3, {"ranker": "ranker-absent"}))
    assert controller.load_now() == "rejected"
    assert "lacks ranker" in (controller.last_error or "")
    write_spec(cfg.canary_path, CanarySpec("exp", 0.3, {"ranker": "ranker-test"}))
    assert controller.load_now() == "rejected"
    assert "same versions" in (controller.last_error or "")
    cfg.canary_path.write_text('{"name": "exp"}', encoding="utf-8")
    assert controller.load_now() == "rejected"
    assert installed.canary is None
    assert controller.info()["running"] is None


def test_the_api_serves_each_arm_its_models_and_logs_the_arm(
    cfg: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    """Candidate users get the pinned version, control users the latest, each marked."""
    _stage(cfg.ranker_dir, "ranker-test-7")
    spec = CanarySpec("exp", 0.5, {"ranker": "ranker-test-7"})
    write_spec(cfg.canary_path, spec)
    users = [f"u_{i:06d}" for i in range(12)]
    with TestClient(create_app(cfg.model_copy(update={"reload_interval_s": 0}))) as client:
        assert client.get("/v1/model").json()["canary"]["running"]["name"] == "exp"
        for user in users:
            response = client.post("/v1/recommend", json={"user_id": user, "k": 5})
            arm = spec.arm(user)
            assert response.headers["x-arm"] == arm
            expected = "ranker-test-7" if arm == CANDIDATE else "ranker-test"
            assert response.json()["model_version"] == expected
    logged = [
        json.loads(line)
        for line in capsys.readouterr().out.splitlines()
        if '"msg":"recommend"' in line
    ]
    assert {(r["experiment"], r["arm"]) for r in logged} == {
        ("exp", CANDIDATE),
        ("exp", CONTROL),
    }
    assert {spec.arm(u) for u in users} == {CANDIDATE, CONTROL}


def test_local_start_promote_and_stop(cfg: Settings) -> None:
    """Start needs the pinned version; promote moves LATEST then removes the spec."""
    target = LocalTarget(cfg)
    with pytest.raises(CanaryError):
        start(target, CanarySpec("exp", 0.1, {"ranker": "ranker-absent"}))
    _stage(cfg.ranker_dir, "ranker-test-7")
    start(target, CanarySpec("exp", 0.1, {"ranker": "ranker-test-7"}))
    assert read_spec(cfg.canary_path) is not None
    promote(target)
    assert (cfg.ranker_dir / "LATEST").read_text(encoding="utf-8").strip() == "ranker-test-7"
    assert read_spec(cfg.canary_path) is None
    with pytest.raises(CanaryError):
        promote(target)


@pytest.mark.asyncio
async def test_a_promotion_keeps_the_canary_until_control_serves_its_versions(
    cfg: Settings,
) -> None:
    """With LATEST already on the candidate, removing the spec waits for the control swap."""
    _stage(cfg.ranker_dir, "ranker-test-7")
    holder = PipelineHolder(build_pipeline(cfg))
    installed = _Installed()
    controller = CanaryController(
        cfg.canary_path,
        lambda pins: build_pipeline(cfg, pins),
        lambda: holder.pipeline,
        installed.install,
        interval_s=1,
        promoted=lambda spec: promoted(cfg, spec),
    )
    write_spec(cfg.canary_path, CanarySpec("exp", 0.3, {"ranker": "ranker-test-7"}))
    assert controller.load_now() == "started"
    promote(LocalTarget(cfg))
    assert await controller.check() == "pending"
    assert await controller.check() == "promoting"
    assert installed.canary is not None
    holder.swap(build_pipeline(cfg))
    await controller.check()
    assert await controller.check() == "stopped"
    assert installed.canary is None
