"""Evaluation config. Its content hash goes into every report."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True)
class LabelConfig:
    """How outcomes become labels: attribution window and grades."""

    window_hours: float = 24.0
    grades: dict[str, int] = field(
        default_factory=lambda: {"view": 1, "add_to_cart": 2, "transaction": 3}
    )


@dataclass(frozen=True)
class SplitConfig:
    """Time split fractions and the cold-start user holdout."""

    val_fraction: float = 0.15
    test_fraction: float = 0.15
    cold_user_fraction: float = 0.05
    cold_user_salt: str = "p1-cold-users"


@dataclass(frozen=True)
class PopularityConfig:
    """Parameters for the popularity baselines."""

    half_life_days: float = 7.0
    top_n: int = 500


@dataclass(frozen=True)
class EvaluationConfig:
    """Cut-offs, bootstrap settings and the evaluation seed."""

    retrieval_k: tuple[int, ...] = (10, 100)
    rerank_k: int = 10
    bootstrap_samples: int = 200
    seed: int = 42


@dataclass(frozen=True)
class EvalConfig:
    """The full evaluation config. Frozen; its hash identifies a run."""

    labels: LabelConfig = field(default_factory=LabelConfig)
    splits: SplitConfig = field(default_factory=SplitConfig)
    popularity: PopularityConfig = field(default_factory=PopularityConfig)
    evaluation: EvaluationConfig = field(default_factory=EvaluationConfig)
    models: tuple[str, ...] = ("random", "global_popularity", "context_popularity")

    def __post_init__(self) -> None:
        """Reject split fractions that leave no room for training."""
        s = self.splits
        if not 0 < s.val_fraction < 1 or not 0 < s.test_fraction < 1:
            raise ValueError("split fractions must be in (0, 1)")
        if s.val_fraction + s.test_fraction >= 1:
            raise ValueError("val + test must leave room for train")
        if not 0 <= s.cold_user_fraction < 1:
            raise ValueError("cold_user_fraction must be in [0, 1)")

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> EvalConfig:
        """Build from a parsed YAML mapping, filling defaults for missing keys."""
        ev = dict(raw.get("evaluation", {}))
        if "retrieval_k" in ev:
            ev["retrieval_k"] = tuple(ev["retrieval_k"])
        return cls(
            labels=LabelConfig(**raw.get("labels", {})),
            splits=SplitConfig(**raw.get("splits", {})),
            popularity=PopularityConfig(**raw.get("popularity", {})),
            evaluation=EvaluationConfig(**ev),
            models=tuple(raw.get("models", cls.models)),
        )

    @classmethod
    def load(cls, path: Path) -> EvalConfig:
        """Read and parse a YAML config file."""
        return cls.from_dict(yaml.safe_load(path.read_text(encoding="utf-8")) or {})

    def to_dict(self) -> dict[str, Any]:
        """Plain JSON-compatible dict (tuples become lists)."""
        return json.loads(json.dumps(asdict(self)))

    @property
    def hash(self) -> str:
        """First 16 hex chars of the SHA-256 of the canonical JSON form."""
        canonical = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
