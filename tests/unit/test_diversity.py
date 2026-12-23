"""Tests for category diversification in evaluation and its config."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from ranker.ranking.diversity import diversify
from ranker.training.baselines import build_models
from ranker.training.config import DiversityConfig, EvalConfig
from ranker.training.dataset import EvalRequest
from ranker.training.ranker import DiversifiedRanker, RankerModel

CATS = {"a1": "a", "a2": "a", "a3": "a", "b1": "b", "b2": "b", "c1": "c"}


def test_decay_one_keeps_the_order() -> None:
    """A decay of 1.0 returns the original order."""
    assert diversify(["a1", "a2", "b1"], [0.9, 0.8, 0.1], CATS, 1.0, 3) == [0, 1, 2]


def test_repeated_categories_are_discounted() -> None:
    """A second item of a placed category is multiplied by the decay once per earlier pick."""
    items = ["a1", "a2", "a3", "b1"]
    probs = [0.9, 0.8, 0.7, 0.5]
    # a2: 0.8 * 0.5 = 0.4 < b1: 0.5, so b1 comes second; then a2 (0.4) beats a3 (0.35).
    assert diversify(items, probs, CATS, 0.5, 4) == [0, 3, 1, 2]


def test_items_without_a_category_are_never_discounted() -> None:
    """Uncategorised items keep their probability however many are placed."""
    items = ["x", "y", "a1"]
    assert diversify(items, [0.9, 0.8, 0.85], {"a1": "a"}, 0.1, 3) == [0, 2, 1]


def test_ties_go_to_the_earlier_item() -> None:
    """Equal discounted values keep the original order."""
    assert diversify(["b1", "c1"], [0.5, 0.5], CATS, 0.5, 2) == [0, 1]


def test_only_the_first_depth_positions_are_diversified() -> None:
    """Positions past ``depth`` follow in their original order."""
    items = ["a1", "a2", "a3", "b1", "b2"]
    probs = [0.9, 0.8, 0.7, 0.6, 0.5]
    assert diversify(items, probs, CATS, 0.1, 2) == [0, 3, 1, 2, 4]


def test_diversity_section_is_optional_and_left_out_of_the_hash() -> None:
    """Without the section the hash is as before; with it, the hash changes."""
    plain = EvalConfig()
    assert plain.diversity is None
    with_section = plain.with_overrides({"diversity": {"category_decay": 0.8}})
    assert with_section.diversity == DiversityConfig(category_decay=0.8)
    assert with_section.hash != plain.hash
    assert with_section.with_overrides({}).hash == with_section.hash


def test_a_decay_outside_the_unit_interval_is_rejected() -> None:
    """Decays of zero or above one are configuration errors."""
    for bad in (0.0, 1.5):
        with pytest.raises(ValueError, match="category_decay"):
            DiversityConfig(category_decay=bad)


class _Base:
    """A fitted-ranker stand-in with canned scored candidates."""

    def __init__(self, scored: list[tuple[str, float, float]] | None) -> None:
        """Return ``scored`` for every request."""
        self._scored = scored
        self.fitted_at: datetime | None = None
        self.fits = 0

    def fit(self, events: list[dict[str, Any]], as_of: datetime) -> None:
        """Record the fit."""
        del events
        self.fitted_at = as_of
        self.fits += 1

    def scored(self, request: EvalRequest) -> list[tuple[str, float, float]] | None:
        """The canned candidates."""
        del request
        return self._scored

    def rank(self, request: EvalRequest, k: int) -> list[str]:
        """The fallback order."""
        del request
        return ["fallback"][:k]

    def score(self, request: EvalRequest, items: list[str]) -> list[float]:
        """Constant scores."""
        del request
        return [0.0] * len(items)


def _request() -> EvalRequest:
    """A request with no fields that matter here."""
    when = datetime(2026, 1, 1, tzinfo=UTC)
    return EvalRequest("r", "u", "", "", "", when, [], [], False, ["a1"])


def test_diversified_ranker_reorders_the_base_and_shares_its_fit() -> None:
    """The wrapper re-orders the base's candidates and fits it only if not yet fitted."""
    base = _Base([("a1", 2.0, 0.9), ("a2", 1.5, 0.8), ("b1", 1.0, 0.5)])
    model = DiversifiedRanker(base, 0.5, CATS, "ranker_diverse")  # type: ignore[arg-type]
    when = datetime(2026, 1, 1, tzinfo=UTC)
    base.fit([], when)
    model.fit([], when)
    assert base.fits == 1
    model.fit([], datetime(2026, 2, 1, tzinfo=UTC))
    assert base.fits == 2
    assert model.rank(_request(), 3) == ["a1", "b1", "a2"]
    assert DiversifiedRanker(_Base(None), 0.5, CATS, "x").rank(_request(), 3) == ["fallback"]  # type: ignore[arg-type]


def test_diverse_models_wrap_the_ranker_built_under_the_base_name() -> None:
    """``ranker_diverse`` shares the ``ranker`` instance and needs a diversity section."""
    cfg = EvalConfig(models=("ranker", "ranker_diverse"))
    with pytest.raises(SystemExit, match="diversity"):
        build_models(cfg, [], {}, dataset=object())  # type: ignore[arg-type]
    cfg = cfg.with_overrides({"diversity": {"category_decay": 0.7}})
    ranker, diverse = build_models(cfg, [], {}, dataset=object())  # type: ignore[arg-type]
    assert isinstance(ranker, RankerModel)
    assert isinstance(diverse, DiversifiedRanker)
    assert diverse.base is ranker and diverse.decay == 0.7 and diverse.name == "ranker_diverse"


def test_a_source_decay_replaces_the_default_for_that_source_only() -> None:
    """``by_source`` sets one source's decay; others keep ``category_decay``."""
    cfg = DiversityConfig(category_decay=0.85, by_source={"als": 0.8})
    assert cfg.decay_for("als") == 0.8
    assert cfg.decay_for("two_tower") == 0.85
    with pytest.raises(ValueError, match="by_source.als"):
        DiversityConfig(by_source={"als": 0.0})
    with pytest.raises(ValueError, match="unknown sources"):
        DiversityConfig(by_source={"bm25": 0.8})


def test_source_decays_change_the_hash_only_when_set() -> None:
    """An empty ``by_source`` keeps the hash of the section without it; a set one changes it."""
    plain = EvalConfig().with_overrides({"diversity": {"category_decay": 0.85}})
    empty = plain.with_overrides({"diversity": {"by_source": {}}})
    tuned = plain.with_overrides({"diversity": {"by_source": {"als": 0.8}}})
    assert empty.hash == plain.hash
    assert tuned.hash != plain.hash


def test_each_diverse_model_takes_the_decay_of_its_candidate_source() -> None:
    """``ranker_als_diverse`` uses the ALS decay and ``ranker_diverse`` the default."""
    cfg = EvalConfig(models=("ranker", "ranker_diverse", "ranker_als", "ranker_als_diverse"))
    cfg = cfg.with_overrides({"diversity": {"category_decay": 0.85, "by_source": {"als": 0.8}}})
    _, diverse, _, als_diverse = build_models(cfg, [], {}, dataset=object())  # type: ignore[arg-type]
    assert isinstance(diverse, DiversifiedRanker) and isinstance(als_diverse, DiversifiedRanker)
    assert (diverse.decay, als_diverse.decay) == (0.85, 0.8)
