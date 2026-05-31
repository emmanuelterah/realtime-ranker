"""Popularity artifact and lookup.

P0 model: decayed, weighted interaction counts. It is deliberately boring — it
is the baseline everything else must beat, and the always-on fallback when
retrieval or ranking degrades.

Lookup order (most specific first):
    surface + locale  ->  surface  ->  locale  ->  global
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

Table = list[tuple[str, float]]


@dataclass(frozen=True, slots=True)
class ScoredItem:
    item_id: str
    score: float
    # Position of the source bucket in the lookup order (0 = most specific).
    # Scores are normalised per bucket, so they are only comparable within a tier.
    tier: int = 0


def _parse_table(rows: Any) -> Table:
    if not isinstance(rows, list):
        return []
    return [(str(row["item_id"]), float(row["score"])) for row in rows]


def _parse_nested(raw: Any) -> dict[str, Table]:
    if not isinstance(raw, dict):
        return {}
    return {str(key): _parse_table(rows) for key, rows in raw.items()}


class PopularityStore:
    def __init__(
        self,
        global_table: Table | None = None,
        by_surface: dict[str, Table] | None = None,
        by_locale: dict[str, Table] | None = None,
        by_surface_locale: dict[str, Table] | None = None,
        version: str = "unloaded",
        meta: dict[str, Any] | None = None,
        loaded: bool = True,
    ) -> None:
        self._global = global_table or []
        self._by_surface = by_surface or {}
        self._by_locale = by_locale or {}
        self._by_surface_locale = by_surface_locale or {}
        self.version = version
        self.meta = meta or {}
        self.loaded = loaded

    @property
    def item_count(self) -> int:
        return len(self._global)

    @classmethod
    def load(cls, path: Path, *, allow_missing: bool = True) -> PopularityStore:
        if not path.exists():
            if not allow_missing:
                raise FileNotFoundError(
                    f"popularity artifact not found at {path}. "
                    "Run `make data && make popularity` first."
                )
            return cls(version="unloaded", loaded=False)

        raw = json.loads(path.read_text(encoding="utf-8"))
        return cls(
            global_table=_parse_table(raw.get("global")),
            by_surface=_parse_nested(raw.get("by_surface")),
            by_locale=_parse_nested(raw.get("by_locale")),
            by_surface_locale=_parse_nested(raw.get("by_surface_locale")),
            version=str(raw.get("version", "unknown")),
            meta=raw.get("meta", {}),
            loaded=True,
        )

    def _bucket_order(self, surface: str, locale: str) -> list[tuple[str, Table]]:
        combined = f"{surface}|{locale}"
        return [
            (f"surface_locale:{combined}", self._by_surface_locale.get(combined, [])),
            (f"surface:{surface}", self._by_surface.get(surface, [])),
            (f"locale:{locale}", self._by_locale.get(locale, [])),
            ("global", self._global),
        ]

    def global_only(
        self, k: int, exclude: list[str] | None = None
    ) -> tuple[list[ScoredItem], str]:
        excluded = set(exclude or ())
        out = [
            ScoredItem(item_id=item_id, score=score, tier=3)
            for item_id, score in self._global
            if item_id not in excluded
        ][:k]
        return out, ("global" if out else "empty")

    def scores(self, surface: str, locale: str) -> dict[str, tuple[int, float]]:
        """Every known item's (tier, score) for a context. Used by offline eval."""
        out: dict[str, tuple[int, float]] = {}
        for tier, (_, table) in enumerate(self._bucket_order(surface, locale)):
            for item_id, score in table:
                out.setdefault(item_id, (tier, score))
        return out

    def recommend(
        self,
        surface: str,
        locale: str,
        k: int,
        exclude: list[str] | None = None,
    ) -> tuple[list[ScoredItem], str]:
        excluded = set(exclude or ())
        seen: set[str] = set()
        out: list[ScoredItem] = []
        used = "empty"

        for tier, (reason, table) in enumerate(self._bucket_order(surface, locale)):
            if not table:
                continue
            for item_id, score in table:
                if item_id in excluded or item_id in seen:
                    continue
                if not out:
                    used = reason
                out.append(ScoredItem(item_id=item_id, score=score, tier=tier))
                seen.add(item_id)
                if len(out) >= k:
                    return out, used

        return out, used
