"""Tests for evaluation config overrides."""

from __future__ import annotations

from pathlib import Path

import pytest

from ranker.training.config import EvalConfig, merge, parse_assignments

CONFIGS = sorted(Path("configs").glob("*.yaml"))


@pytest.mark.parametrize("path", CONFIGS, ids=[p.name for p in CONFIGS])
def test_empty_overrides_keep_the_config_and_its_hash(path: Path) -> None:
    """Round-tripping a committed config through overrides changes nothing."""
    cfg = EvalConfig.load(path)
    assert cfg.with_overrides({}) == cfg
    assert cfg.with_overrides({}).hash == cfg.hash


def test_overrides_change_only_the_named_values() -> None:
    """A nested override replaces one field and leaves its siblings alone."""
    cfg = EvalConfig().with_overrides({"two_tower": {"epochs": 3}, "models": ["als"]})
    assert cfg.two_tower.epochs == 3
    assert cfg.two_tower.dim == EvalConfig().two_tower.dim
    assert cfg.models == ("als",)
    assert cfg.hash != EvalConfig().hash


def test_unknown_override_keys_are_rejected() -> None:
    """A misspelled key fails instead of being ignored."""
    with pytest.raises(TypeError):
        EvalConfig().with_overrides({"ranker": {"num_leafs": 63}})


def test_parse_assignments_builds_nested_yaml_values() -> None:
    """Dotted keys nest and values parse as YAML scalars and lists."""
    assert parse_assignments(["ranker.seed=1", "ranker.learning_rate=0.1", "models=[a, b]"]) == {
        "ranker": {"seed": 1, "learning_rate": 0.1},
        "models": ["a", "b"],
    }


def test_parse_assignments_rejects_a_missing_value() -> None:
    """An assignment without ``=`` is an error."""
    with pytest.raises(ValueError):
        parse_assignments(["ranker.seed"])


def test_merge_does_not_modify_its_inputs() -> None:
    """Merging returns a new dict and leaves both arguments unchanged."""
    base = {"a": {"b": 1, "c": 2}}
    overrides = {"a": {"b": 5}}
    assert merge(base, overrides) == {"a": {"b": 5, "c": 2}}
    assert base == {"a": {"b": 1, "c": 2}}
    assert overrides == {"a": {"b": 5}}
