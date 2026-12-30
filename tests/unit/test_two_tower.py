"""Tests for two-tower training and export."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from ranker.retrieval.artifact import load
from ranker.retrieval.tower import UserTowerWeights
from ranker.training.build_retrieval import check_parity
from ranker.training.config import AlsConfig, TwoTowerConfig
from ranker.training.dataset import EvalRequest
from ranker.training.two_tower import (
    TwoTowerModel,
    als_item_factors,
    build_examples,
    build_vocabs,
    to_artifact,
    train,
)

CFG = TwoTowerConfig(
    dim=8, id_dim=8, hidden=16, epochs=3, hard_negative_start_epoch=1, batch_size=32
)
T0 = datetime(2026, 5, 1, tzinfo=UTC)


class NullFallback:
    """Fallback that is never expected to rank."""

    def fit(self, events: list[dict], as_of: datetime) -> None:
        """No-op."""

    def rank(self, request: EvalRequest, k: int) -> list[str]:
        """Fail: the model should not fall back here."""
        raise AssertionError("fallback used")

    def score(self, request: EvalRequest, items: list[str]) -> list[float]:
        """Fail: the model should not fall back here."""
        raise AssertionError("fallback used")


def _events(users: int = 30) -> list[dict]:
    """Users in two groups, each viewing items of its own group, in time order."""
    events = []
    for step in range(6):
        for u in range(users):
            group = u % 2
            events.append(
                {
                    "event_id": f"e{step}_{u}",
                    "event_type": "view",
                    "user_id": f"u{u}",
                    "item_id": f"g{group}_i{(u + step) % 6}",
                    "ts": T0 + timedelta(minutes=step * 100 + u),
                    "surface": "home_feed",
                    "context": {"locale": "en-US", "device": "mobile"},
                }
            )
    return events


def _catalog() -> list[str]:
    """Every item in ``_events``."""
    return sorted({f"g{g}_i{i}" for g in (0, 1) for i in range(6)})


def test_examples_use_only_earlier_history() -> None:
    """Each example's history is the user's items strictly before the target event."""
    events = _events(users=2)
    vocabs = build_vocabs(events, {})
    row = {i: n for n, i in enumerate(_catalog())}
    ex, finals = build_examples(events, vocabs, row, history_len=3)
    first_u0 = next(n for n in range(len(ex)) if ex.target[n] == row["g0_i0"])
    assert not ex.history[first_u0].any()
    assert ex.history.shape[1] == 3
    assert finals["u0"][0] == vocabs.items.index(events[-2]["item_id"])


def test_training_is_deterministic() -> None:
    """Same data and seed give identical item vectors."""
    a = to_artifact(train(_events(), _catalog(), {}, CFG), CFG, "a", {})
    b = to_artifact(train(_events(), _catalog(), {}, CFG), CFG, "b", {})
    assert np.array_equal(a.item_vectors, b.item_vectors)


def test_numpy_tower_matches_torch() -> None:
    """The exported NumPy user tower reproduces the torch user tower."""
    result = train(_events(), _catalog(), {}, CFG)
    assert check_parity(result, to_artifact(result, CFG, "v", {})) < 1e-5


@pytest.mark.parametrize(
    "options",
    [
        {"pooling": "position"},
        {"history_space": "item"},
        {"history_space": "item", "residual": True},
        {"pooling": "position", "history_space": "item", "residual": True, "softmax": "full"},
        {"pooling": "attention"},
        {"pooling": "attention", "history_space": "item", "residual": True},
        {"pooling": "interests", "hard_negative_start_epoch": 99},
        {
            "pooling": "interests",
            "interests": 3,
            "history_space": "item",
            "residual": True,
            "hard_negative_start_epoch": 99,
        },
    ],
)
def test_numpy_tower_matches_torch_for_every_tower_option(
    options: dict[str, object], tmp_path: Path
) -> None:
    """Each pooling, history-space and residual option exports a NumPy tower that matches
    torch, and survives a save and load."""
    cfg = replace(CFG, **options)  # type: ignore[arg-type]
    result = train(_events(), _catalog(), {}, cfg)
    artifact = to_artifact(result, cfg, "v", {})
    assert check_parity(result, artifact) < 1e-5
    loaded = load(artifact.save(tmp_path))
    vector = loaded.tower.forward([1, 2, 3], "home_feed", "en-US", "mobile")
    assert np.allclose(vector, artifact.tower.forward([1, 2, 3], "home_feed", "en-US", "mobile"))
    longer = [1, 2, 3] * 10
    assert artifact.tower.forward(longer, "home_feed", "en-US", "mobile").shape == vector.shape


def test_tower_options_are_validated() -> None:
    """Unknown options, a residual over id embeddings, and attention heads that do not
    divide the pooled dimension are refused."""
    for options in (
        {"pooling": "max"},
        {"history_space": "x"},
        {"softmax": "x"},
        {"residual": True},
        {"pooling": "attention", "attention_heads": 0},
        {"pooling": "attention", "attention_heads": 7},
        {"als_inputs": "user"},
        {"pooling": "interests", "interests": 0},
        {"pooling": "interests", "hard_negative_start_epoch": 0},
    ):
        with pytest.raises(ValueError):
            replace(CFG, **options)  # type: ignore[arg-type]


def test_artifacts_without_the_optional_weights_still_load() -> None:
    """Weights saved before the options existed load with the options off."""
    weights = to_artifact(train(_events(), _catalog(), {}, CFG), CFG, "v", {}).tower.w
    arrays = weights.arrays()
    assert "position_logits" not in arrays and "residual" not in arrays
    assert UserTowerWeights.from_arrays(arrays).history_vectors is None


@pytest.mark.slow
def test_model_learns_groups() -> None:
    """Top-3 retrievals mostly come from the user's own item group (chance is 50%)."""
    cfg = TwoTowerConfig(
        dim=16, id_dim=16, hidden=32, epochs=15, batch_size=32, hard_negative_start_epoch=5
    )
    model = TwoTowerModel(cfg, _catalog(), {}, fallback=NullFallback())
    model.fit(_events(), T0 + timedelta(days=30))
    same_group = 0
    for u in range(30):
        group = u % 2
        history = [f"g{group}_i{(u + s) % 6}" for s in (5, 4, 3)]
        req = EvalRequest("r", f"u{u}", "home_feed", "en-US", "mobile", T0, [], [], False, history)
        same_group += sum(i.startswith(f"g{group}_") for i in model.rank(req, 3))
    assert same_group / 90 >= 0.7


def test_property_tokens_shape_the_item_tower(tmp_path: Path) -> None:
    """With property tokens the item tower reads them, the export matches torch, and an
    item outside the training events still gets its tokens' vector."""
    tokens = {item: [f"group:{item[:2]}", f"size:{item[-1]}"] for item in _catalog()}
    tokens["g0_i9"] = ["group:g0"]
    path = tmp_path / "tokens.json"
    path.write_text(json.dumps(tokens), encoding="utf-8")
    cfg = replace(CFG, item_tokens=str(path), history_space="item")
    catalog = [*_catalog(), "g0_i9"]
    result = train(_events(), catalog, {}, cfg)
    assert result.item_features is not None and result.item_features.shape == (13, 2)
    assert len(result.vocabs.features) == 1 + 2 + 6
    artifact = to_artifact(result, cfg, "v", {})
    assert check_parity(result, artifact) < 1e-5
    unseen = artifact.item_vectors[catalog.index("g0_i9")]
    bare = to_artifact(train(_events(), catalog, {}, replace(cfg, item_tokens="")), cfg, "v", {})
    assert not np.allclose(unseen, bare.item_vectors[catalog.index("g0_i9")])


def test_als_factors_feed_the_item_tower() -> None:
    """With ALS inputs the item tower reads each item's factors, the export matches torch,
    an item ALS never saw gets zeros, and training without factors is refused."""
    factors = als_item_factors(AlsConfig(factors=4, iterations=3), _events())
    assert len(factors) == 12 and all(v.shape == (4,) for v in factors.values())
    cfg = replace(CFG, als_inputs="item", history_space="item", residual=True)
    catalog = [*_catalog(), "g0_i9"]
    result = train(_events(), catalog, {}, cfg, factors)
    assert result.item_als is not None and result.item_als.shape == (13, 4)
    assert not result.item_als[catalog.index("g0_i9")].any()
    artifact = to_artifact(result, cfg, "v", {})
    assert check_parity(result, artifact) < 1e-5
    plain = to_artifact(
        train(_events(), catalog, {}, replace(cfg, als_inputs="none")), cfg, "v", {}
    )
    assert not np.allclose(artifact.item_vectors, plain.item_vectors)
    with pytest.raises(ValueError, match="ALS item factors"):
        train(_events(), catalog, {}, cfg)


def test_the_model_fits_als_for_its_item_tower() -> None:
    """``TwoTowerModel`` fits ALS on the same events when its config asks for ALS inputs."""
    cfg = replace(CFG, als_inputs="item", history_space="item")
    model = TwoTowerModel(cfg, _catalog(), {}, NullFallback(), AlsConfig(factors=4, iterations=2))
    model.fit(_events(), T0 + timedelta(days=30))
    assert model.artifact is not None and model.artifact.item_vectors.shape == (12, 8)


def test_several_interests_give_one_vector_each_and_search_takes_the_best() -> None:
    """With interests the tower returns one unit vector per interest, the search merges
    their results by each item's best score, and the model scores and ranks by it."""
    cfg = replace(CFG, pooling="interests", interests=3, hard_negative_start_epoch=99)
    model = TwoTowerModel(cfg, _catalog(), {}, NullFallback())
    model.fit(_events(), T0 + timedelta(days=30))
    assert model.artifact is not None
    vectors = model.artifact.tower.forward([1, 2], "home_feed", "en-US", "mobile")
    assert vectors.shape == (3, 8) and np.allclose(np.linalg.norm(vectors, axis=1), 1.0)
    items, scores = model.artifact.search(vectors, 5)
    best = (model.artifact.item_vectors @ vectors.T).max(axis=1)
    expected = sorted(range(12), key=lambda i: -best[i])[:5]
    assert items == [model.artifact.item_ids[i] for i in expected]
    assert np.allclose(scores, best[expected], atol=1e-5)
    req = EvalRequest("r", "u0", "home_feed", "en-US", "mobile", T0, [], [], False, ["g0_i1"])
    ranked = model.rank(req, 3)
    assert model.exact_rank(req, 3) == ranked
    assert model.score(req, ranked) == sorted(model.score(req, ranked), reverse=True)


def test_hard_negatives_are_refused_for_several_interests() -> None:
    """Mining hard negatives needs one user vector, so the config rejects it early."""
    with pytest.raises(ValueError, match="hard negatives"):
        replace(CFG, pooling="interests", hard_negative_start_epoch=0)
