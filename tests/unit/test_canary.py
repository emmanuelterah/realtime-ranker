"""Tests for canaries: specs, layers, user assignment, serving variants, and the CLI."""

from __future__ import annotations

import asyncio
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
    Experiments,
    arm_of,
    bucket_of,
    read_spec,
    write_spec,
)
from ranker.common.config import Settings
from ranker.serving.app import build_pipeline, build_variant, create_app, promoted
from ranker.serving.canary import Canary, CanaryController, served_by
from ranker.serving.reload import versions
from ranker.sync.canary import LocalTarget, promote, start, stop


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


def _controller(
    cfg: Settings, holder: PipelineHolder | None = None
) -> tuple[CanaryController, _Installed]:
    """A controller over ``cfg`` and what it installs."""
    holder = holder or PipelineHolder(build_pipeline(cfg))
    installed = _Installed()
    controller = CanaryController(
        cfg.canary_path,
        lambda pins, params, cache: build_variant(cfg, pins, params, cache),
        lambda: holder.pipeline,
        installed.install,
        interval_s=1,
        promoted=lambda spec: promoted(cfg, spec),
    )
    return controller, installed


def _one(name: str, share: float, **kw: object) -> Experiments:
    """A spec with one experiment."""
    return Experiments((CanarySpec(name, share, **kw),))  # type: ignore[arg-type]


def test_experiments_reject_bad_names_shares_pins_and_params() -> None:
    """An experiment needs a plain name, a share in (0, 1), and known pins or parameters."""
    CanarySpec("ranker-7", 0.1, {"ranker": "ranker-7"})
    CanarySpec("diverse", 0.1, params={"category_decay": 0.7})
    for name, share, pins, params in (
        ("bad name", 0.1, {"ranker": "r"}, {}),
        ("x", 0.0, {"ranker": "r"}, {}),
        ("x", 1.0, {"ranker": "r"}, {}),
        ("x", 0.1, {}, {}),
        ("x", 0.1, {"popularity": "p"}, {}),
        ("x", 0.1, {"ranker": "../escape"}, {}),
        ("x", 0.1, {}, {"temperature": 1.0}),
        ("x", 0.1, {}, {"category_decay": 1.5}),
    ):
        with pytest.raises(CanaryError):
            CanarySpec(name, share, pins, params)
    for pins in (
        {"retrieval": "t1", "als": "a1"},
        {"ranker": "r1", "ranker_als": "ra1"},
        {"retrieval": "t1", "ranker_als": "ra1"},
        {"als": "a1", "ranker": "r1"},
    ):
        with pytest.raises(CanaryError, match="both candidate sources"):
            CanarySpec("x", 0.1, pins)
    CanarySpec("x", 0.1, {"retrieval": "t1", "ranker": "r1"})
    CanarySpec("x", 0.1, {"als": "a1", "ranker_als": "ra1"})
    with pytest.raises(CanaryError):
        CanarySpec.from_json({"name": "x", "versions": {"ranker": "r"}})
    with pytest.raises(CanaryError):
        Experiments.from_json([1])


def test_specs_refuse_layers_that_change_the_same_thing() -> None:
    """Two layers may not pin one family or set one parameter; a layer needs a control;
    names are unique; the variants are capped."""
    a = CanarySpec("a", 0.1, {"ranker": "r1"})
    with pytest.raises(CanaryError, match="both change two_tower"):
        Experiments((a, CanarySpec("b", 0.1, {"retrieval": "t2"})))
    Experiments((a, CanarySpec("b", 0.1, {"retrieval": "t2"}, layer="a")))
    with pytest.raises(CanaryError, match="both change category_decay"):
        Experiments(
            (
                CanarySpec("c", 0.1, params={"category_decay": 0.5}),
                CanarySpec("d", 0.1, params={"category_decay": 0.7}),
            )
        )
    with pytest.raises(CanaryError, match="no control"):
        Experiments((a, CanarySpec("b", 0.9, {"ranker": "r2"}, layer="a")))
    with pytest.raises(CanaryError, match="different candidate sources"):
        Experiments(
            (
                CanarySpec("tt", 0.1, {"ranker": "r1"}, layer="tt"),
                CanarySpec("als", 0.1, {"ranker_als": "ra1"}, layer="als"),
            )
        )
    with pytest.raises(CanaryError, match="unique"):
        Experiments((a, CanarySpec("a", 0.1, params={"retrieval_candidates": 50})))
    many = tuple(
        CanarySpec(f"p{i}", 0.1, params={"category_decay": 0.5}, layer="p") for i in range(4)
    )
    with pytest.raises(CanaryError, match="pipelines"):
        Experiments(
            (
                *many,
                CanarySpec("q", 0.1, {"ranker": "r"}),
                CanarySpec("s", 0.1, params={"retrieval_candidates": 50}),
            )
        )


def test_specs_round_trip_and_read_the_single_form(tmp_path: Path) -> None:
    """A written spec reads back equal; the older single form is one experiment in its own
    layer; no file reads as ``None``; bad JSON raises."""
    path = tmp_path / "canary.json"
    assert read_spec(path) is None
    spec = Experiments(
        (
            CanarySpec("exp", 0.25, {"ranker": "ranker-7", "retrieval": "tt-3"}, layer="ranking"),
            CanarySpec("div", 0.2, params={"category_decay": 0.7}),
        )
    )
    write_spec(path, spec)
    assert read_spec(path) == spec
    path.write_text(json.dumps({"name": "old", "share": 0.1, "versions": {"ranker": "r"}}))
    assert read_spec(path) == _one("old", 0.1, versions={"ranker": "r"})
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
    single = _one("exp-a", 0.2, versions={"ranker": "r"})
    assert all(single.assign(u)["exp-a"] == arm_of("exp-a", 0.2, u) for u in users[:500])


def test_a_layer_splits_users_and_layers_overlap_independently() -> None:
    """In a layer a user is in at most one experiment and the rest share a control; across
    layers candidate arms overlap at the product of the shares."""
    spec = Experiments(
        (
            CanarySpec("r7", 0.1, {"ranker": "r7"}, layer="ranking"),
            CanarySpec("r8", 0.2, {"ranker": "r8"}, layer="ranking"),
            CanarySpec("div", 0.3, params={"category_decay": 0.7}),
        )
    )
    users = [f"u{i}" for i in range(40_000)]
    arms = [spec.assign(u) for u in users]
    r7 = [a for a in arms if a.get("r7") == CANDIDATE]
    r8 = [a for a in arms if a.get("r8") == CANDIDATE]
    control = [a for a in arms if a.get("r7") == CONTROL]
    assert all("r8" not in a for a in r7) and all("r7" not in a for a in r8)
    assert all(a.get("r8") == CONTROL for a in control)
    assert abs(len(r7) / len(users) - 0.1) < 0.01 and abs(len(r8) / len(users) - 0.2) < 0.01
    assert abs(len(control) / len(users) - 0.7) < 0.01
    both = sum(1 for a in r8 if a["div"] == CANDIDATE)
    assert abs(both / len(users) - 0.2 * 0.3) < 0.006
    assert spec.control_share("r8") == pytest.approx(0.7)
    assert sorted(spec.variants()) == sorted(
        [(), ("r7",), ("r8",), ("div",), ("r7", "div"), ("r8", "div")]
    )
    assert spec.overrides(("r8", "div")) == ({"ranker": "r8"}, {"category_decay": 0.7})


@pytest.mark.asyncio
async def test_controller_starts_updates_and_stops_the_experiments(cfg: Settings) -> None:
    """A settled spec starts a pipeline per variant; removing it stops them."""
    _stage(cfg.ranker_dir, "ranker-test-7")
    controller, installed = _controller(cfg)
    assert await controller.check() == "idle"
    write_spec(cfg.canary_path, _one("exp", 0.3, versions={"ranker": "ranker-test-7"}))
    assert await controller.check() == "pending"
    assert await controller.check() == "started"
    assert installed.canary is not None
    assert versions(installed.canary.pipelines[("exp",)])["ranker"] == "ranker-test-7"
    labels = {"experiment": "exp", "component": "ranker", "version": "ranker-test-7"}
    assert REGISTRY.get_sample_value("ranker_canary_info", labels) == 0.3
    spec = Experiments(
        (
            CanarySpec("exp", 0.5, {"ranker": "ranker-test-7"}),
            CanarySpec("div", 0.2, params={"category_decay": 0.5, "retrieval_candidates": 40}),
        )
    )
    write_spec(cfg.canary_path, spec)
    await controller.check()
    assert await controller.check() == "updated"
    pipelines = installed.canary.pipelines
    assert set(pipelines) == {("exp",), ("div",), ("exp", "div")}
    assert pipelines[("div",)].category_decay == 0.5
    assert pipelines[("exp", "div")].ranker is pipelines[("exp",)].ranker
    param = {"experiment": "div", "component": "param:category_decay", "version": "0.5"}
    assert REGISTRY.get_sample_value("ranker_canary_info", param) == 0.2
    cfg.canary_path.unlink()
    await controller.check()
    assert await controller.check() == "stopped"
    assert installed.canary is None
    assert REGISTRY.get_sample_value("ranker_canary_info", labels) is None


@pytest.mark.asyncio
async def test_a_transient_canary_failure_is_retried(cfg: Settings) -> None:
    """A failed build is not cached as acted; the next check retries the same spec."""
    _stage(cfg.ranker_dir, "ranker-test-7")
    holder = PipelineHolder(build_pipeline(cfg))
    installed = _Installed()
    attempts = 0

    def build(pins: object, params: object, cache: dict[object, object]) -> object:
        """Fail once, then build the variant."""
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("transient")
        return build_variant(cfg, pins, params, cache)  # type: ignore[arg-type]

    controller = CanaryController(
        cfg.canary_path,
        build,  # type: ignore[arg-type]
        lambda: holder.pipeline,
        installed.install,
        interval_s=1,
        promoted=lambda spec: promoted(cfg, spec),
    )
    write_spec(cfg.canary_path, _one("exp", 0.3, versions={"ranker": "ranker-test-7"}))
    assert await controller.check() == "pending"
    assert await controller.check() == "failed"
    assert await controller.check() == "started"
    assert installed.canary is not None


@pytest.mark.asyncio
async def test_the_canary_loop_survives_a_check_exception(
    cfg: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unexpected exception in one check is recorded and the loop keeps polling."""
    controller, _ = _controller(cfg)
    controller._interval_s = 0.01
    calls = 0
    original = controller.check

    async def flaky() -> str:
        """Raise on the first check, then check normally."""
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("boom")
        return await original()

    monkeypatch.setattr(controller, "check", flaky)
    controller.start()
    try:
        for _ in range(100):
            if calls >= 2:
                break
            await asyncio.sleep(0.01)
    finally:
        await controller.close()
    assert calls >= 2


def test_controller_refuses_missing_identical_and_malformed_candidates(cfg: Settings) -> None:
    """An absent version, the control's own versions, or a bad spec serve no experiment."""
    controller, installed = _controller(cfg)
    write_spec(cfg.canary_path, _one("exp", 0.3, versions={"ranker": "ranker-absent"}))
    assert controller.load_now() == "rejected"
    assert "lacks ranker" in (controller.last_error or "")
    write_spec(cfg.canary_path, _one("exp", 0.3, versions={"ranker": "ranker-test"}))
    assert controller.load_now() == "rejected"
    assert "same versions" in (controller.last_error or "")
    cfg.canary_path.write_text('{"name": "exp"}', encoding="utf-8")
    assert controller.load_now() == "rejected"
    assert installed.canary is None
    assert controller.info()["running"] is None


def test_the_api_serves_each_variant_and_logs_the_arms(
    cfg: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each user is served by its variant, with its arms in a header and the request log."""
    _stage(cfg.ranker_dir, "ranker-test-7")
    spec = Experiments(
        (
            CanarySpec("exp", 0.5, {"ranker": "ranker-test-7"}),
            CanarySpec("div", 0.5, params={"retrieval_candidates": 20}),
        )
    )
    write_spec(cfg.canary_path, spec)
    users = [f"u_{i:06d}" for i in range(16)]
    with TestClient(create_app(cfg.model_copy(update={"reload_interval_s": 0}))) as client:
        running = client.get("/v1/model").json()["canary"]["running"]
        assert {e["name"] for e in running["experiments"]} == {"exp", "div"}
        for user in users:
            response = client.post("/v1/recommend", json={"user_id": user, "k": 5})
            arms = spec.assign(user)
            assert response.headers["x-arm"] == ",".join(
                f"{e}={a}" for e, a in sorted(arms.items())
            )
            expected = "ranker-test-7" if arms["exp"] == CANDIDATE else "ranker-test"
            assert response.json()["model_version"] == expected
    logged = [
        json.loads(line)
        for line in capsys.readouterr().out.splitlines()
        if '"msg":"recommend"' in line
    ]
    assert {tuple(sorted(r["arms"].items())) for r in logged} == {
        tuple(sorted(spec.assign(u).items())) for u in users
    }
    assert len({tuple(sorted(spec.assign(u).items())) for u in users}) == 4


def test_local_start_promote_and_stop(cfg: Settings) -> None:
    """Start adds experiments once their versions exist; promote moves LATEST and drops the
    experiment; a parameter experiment cannot be promoted; stop removes experiments."""
    target = LocalTarget(cfg)
    with pytest.raises(CanaryError):
        start(target, CanarySpec("exp", 0.1, {"ranker": "ranker-absent"}))
    _stage(cfg.ranker_dir, "ranker-test-7")
    start(target, CanarySpec("exp", 0.1, {"ranker": "ranker-test-7"}))
    start(target, CanarySpec("div", 0.2, params={"category_decay": 0.7}))
    with pytest.raises(CanaryError, match="name one"):
        promote(target)
    with pytest.raises(CanaryError, match="RANKER_CATEGORY_DECAY=0.7"):
        promote(target, "div")
    promote(target, "exp")
    assert (cfg.ranker_dir / "LATEST").read_text(encoding="utf-8").strip() == "ranker-test-7"
    remaining = read_spec(cfg.canary_path)
    assert remaining is not None and [e.name for e in remaining.items] == ["div"]
    stop(target, "div")
    assert read_spec(cfg.canary_path) is None
    with pytest.raises(CanaryError):
        promote(target)


def test_pinned_retrievers_fail_closed_and_select_the_pinned_source(
    cfg: Settings, als_dir: Path, ranker_als_dir: Path
) -> None:
    """A missing pinned retriever never falls back to another source at LATEST; a ranker
    pin selects its candidate source at LATEST; no pin keeps configured-then-fallback."""
    both = cfg.model_copy(update={"als_dir": als_dir, "als_ranker_dir": ranker_als_dir})
    assert build_variant(both, {"retrieval": "missing"}, {}, {}).retriever is None
    assert build_variant(both, {"als": "missing"}, {}, {}).retriever is None
    configured = build_variant(both, {}, {}, {})
    assert configured.retriever is not None and configured.retriever.name == "two_tower"
    selected = build_variant(both, {"ranker_als": "ranker-als-test"}, {}, {})
    assert selected.retriever is not None and selected.retriever.name == "als"
    assert selected.ranker is not None and selected.ranker.version == "ranker-als-test"


def test_controller_fails_closed_on_unserved_pins_even_with_params(
    cfg: Settings, als_dir: Path, ranker_als_dir: Path, tmp_path: Path
) -> None:
    """A pinned retriever that fails does not fall back to the other source, and parameters
    do not let a missing pinned ranker pass."""
    both = cfg.model_copy(update={"als_dir": als_dir, "als_ranker_dir": ranker_als_dir})
    controller, installed = _controller(both)
    write_spec(both.canary_path, _one("exp", 0.2, versions={"retrieval": "missing"}))
    assert controller.load_now() == "rejected"
    assert "lacks retrieval" in (controller.last_error or "")
    assert installed.canary is None

    no_ranker = cfg.model_copy(update={"ranker_dir": tmp_path / "absent-ranker"})
    controller, installed = _controller(no_ranker)
    write_spec(
        no_ranker.canary_path,
        _one(
            "exp",
            0.2,
            versions={"ranker": "missing"},
            params={"category_decay": 0.5},
        ),
    )
    assert controller.load_now() == "rejected"
    assert "does not serve pinned ranker missing" in (controller.last_error or "")
    assert installed.canary is None


def test_served_by_compares_source_specific_artifact_identity(
    cfg: Settings, als_dir: Path, ranker_als_dir: Path
) -> None:
    """A control serving ALS does not count as serving a two-tower ranker pin, even with a
    matching version string."""
    als_cfg = cfg.model_copy(
        update={
            "candidate_source": "als",
            "als_dir": als_dir,
            "als_ranker_dir": ranker_als_dir,
        }
    )
    control = build_pipeline(als_cfg)
    assert served_by(control, CanarySpec("x", 0.1, {"als": "als-test"}))
    assert served_by(control, CanarySpec("x", 0.1, {"ranker_als": "ranker-als-test"}))
    assert not served_by(control, CanarySpec("x", 0.2, {"ranker": "ranker-als-test"}))
    with_params = CanarySpec(
        "x", 0.1, {"ranker_als": "ranker-als-test"}, {"category_decay": 0.5}
    )
    assert not served_by(control, with_params)


@pytest.mark.asyncio
async def test_a_promotion_keeps_the_canary_until_control_serves_its_versions(
    cfg: Settings,
) -> None:
    """With LATEST already on the candidate, dropping the experiment waits for the control
    swap, and the experiment stops assigning arms once control serves its versions."""
    _stage(cfg.ranker_dir, "ranker-test-7")
    holder = PipelineHolder(build_pipeline(cfg))
    controller, installed = _controller(cfg, holder)
    write_spec(cfg.canary_path, _one("exp", 0.3, versions={"ranker": "ranker-test-7"}))
    assert controller.load_now() == "started"
    promote(LocalTarget(cfg))
    assert await controller.check() == "pending"
    assert await controller.check() == "promoting"
    assert installed.canary is not None
    holder.swap(build_pipeline(cfg))
    assert installed.canary.route("u_000001", holder.pipeline)[2] == {}
    await controller.check()
    assert await controller.check() == "stopped"
    assert installed.canary is None
