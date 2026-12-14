"""Category diversification of a ranked list, shared by evaluation and serving."""

from __future__ import annotations

from collections.abc import Mapping, Sequence


def diversify(
    items: Sequence[str],
    probs: Sequence[float],
    categories: Mapping[str, str],
    decay: float,
    depth: int,
) -> list[int]:
    """Positions of ``items`` (given best first) in diversified order.

    The first ``depth`` positions are filled greedily: each takes the item with the
    highest ``prob × decay ** n``, where ``n`` counts items of its category already
    placed, ties going to the earlier item. Items without a category are never
    discounted. The rest follow in their original order. ``decay`` 1.0 returns the
    original order.
    """
    order = list(range(len(items)))
    if decay >= 1.0 or depth <= 0:
        return order
    placed: dict[str, int] = {}
    remaining = order
    out: list[int] = []
    for _ in range(min(depth, len(items))):
        best = remaining[0]
        best_value = -1.0
        for i in remaining:
            category = categories.get(items[i])
            value = probs[i] * decay ** placed.get(category, 0) if category else probs[i]
            if value > best_value:
                best, best_value = i, value
        out.append(best)
        remaining = [i for i in remaining if i != best]
        category = categories.get(items[best])
        if category:
            placed[category] = placed.get(category, 0) + 1
    return out + remaining
