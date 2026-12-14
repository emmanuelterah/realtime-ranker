"""Tests for category diversification."""

from __future__ import annotations

from ranker.ranking.diversity import diversify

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
