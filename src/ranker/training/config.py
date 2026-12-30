"""Evaluation config."""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml


def merge(base: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    """``base`` with ``overrides`` applied recursively; neither input is modified."""
    out = copy.deepcopy(base)
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def parse_assignments(assignments: list[str]) -> dict[str, Any]:
    """Nested overrides from ``section.key=value`` strings; values are parsed as YAML.

    ``["ranker.seed=1", "models=[ranker]"]`` gives
    ``{"ranker": {"seed": 1}, "models": ["ranker"]}``.
    """
    out: dict[str, Any] = {}
    for assignment in assignments:
        path, sep, raw = assignment.partition("=")
        if not sep or not path:
            raise ValueError(f"expected key=value, got {assignment!r}")
        *parents, leaf = path.split(".")
        node = out
        for part in parents:
            node = node.setdefault(part, {})
        node[leaf] = yaml.safe_load(raw)
    return out


def add_override_argument(parser: argparse.ArgumentParser) -> None:
    """Add a repeatable ``--set SECTION.KEY=VALUE`` option, collected in ``args.set``."""
    parser.add_argument(
        "--set",
        action="append",
        default=[],
        metavar="SECTION.KEY=VALUE",
        help="override a config value, e.g. --set ranker.seed=1 (repeatable)",
    )


def fingerprint(section: Any) -> str:
    """First 16 hex chars of the SHA-256 of a config dataclass's canonical JSON form."""
    canonical = json.dumps(asdict(section), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


# Models that can produce a ranker's candidates.
CANDIDATE_SOURCES = ("two_tower", "als")


@dataclass(frozen=True)
class LabelConfig:
    """Attribution window and grades."""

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
    cold_user_salt: str = "cold-users"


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
class AlsConfig:
    """Implicit-feedback matrix factorisation."""

    factors: int = 32
    iterations: int = 10
    regularization: float = 0.1
    alpha: float = 10.0
    seed: int = 7


@dataclass(frozen=True)
class TwoTowerConfig:  # pylint: disable=too-many-instance-attributes
    """Two-tower retrieval model and its training."""

    dim: int = 64
    id_dim: int = 32
    context_dim: int = 8
    hidden: int = 128
    history_len: int = 20
    epochs: int = 8
    batch_size: int = 256
    learning_rate: float = 0.005
    weight_decay: float = 1e-6
    temperature: float = 0.05
    hard_negative_start_epoch: int = 3
    hard_negative_pool: int = 20
    hnsw_m: int = 32
    hnsw_ef_construction: int = 200
    hnsw_ef_search: int = 128
    threads: int = 1
    seed: int = 11
    # How the user tower pools history: "mean", "position" (learned weights per position,
    # most recent first), "attention" (one transformer layer over the history with
    # position embeddings, read at the most recent position) or "interests" (one pooling
    # per interest, each with a learned query and position weights, giving one user
    # vector per interest; an item scores its best inner product over them).
    pooling: str = "mean"
    # User vectors with pooling "interests".
    interests: int = 2
    # Heads of the attention layer; must divide the pooled dimension.
    attention_heads: int = 2
    # JSON file of item id -> property tokens, averaged into the item tower; empty for none.
    item_tokens: str = ""
    # What it pools: "id" (the item-id embedding) or "item" (the item tower's output
    # vectors, the space candidates are searched in).
    history_space: str = "id"
    # Add the pooled history, scaled by a learned weight, to the user vector ("item" only).
    residual: bool = False
    # "sampled": in-batch negatives with logQ correction; "full": softmax over every item.
    softmax: str = "sampled"
    # ALS item factors, fitted with the ``als`` section on the same events, as an input of
    # the item tower: "none"; "item" for a learned projection of each item's factors next
    # to its id embedding; "only" for the projection in place of the id embedding.
    als_inputs: str = "none"

    def __post_init__(self) -> None:
        """Reject unknown pooling, history space, softmax or ALS inputs, a residual over
        ids, and attention heads that do not divide the pooled dimension."""
        if self.pooling not in ("mean", "position", "attention", "interests"):
            raise ValueError("pooling must be mean, position, attention or interests")
        if self.pooling == "interests" and self.interests < 1:
            raise ValueError("interests must be at least 1")
        if self.pooling == "interests" and self.hard_negative_start_epoch < self.epochs:
            raise ValueError(
                "hard negatives are not mined for several user vectors; "
                "set hard_negative_start_epoch >= epochs"
            )
        pooled = self.dim if self.history_space == "item" else self.id_dim
        if self.pooling == "attention" and (
            self.attention_heads < 1 or pooled % self.attention_heads
        ):
            raise ValueError("attention_heads must divide the pooled dimension")
        if self.history_space not in ("id", "item"):
            raise ValueError("history_space must be id or item")
        if self.softmax not in ("sampled", "full"):
            raise ValueError("softmax must be sampled or full")
        if self.residual and self.history_space != "item":
            raise ValueError("a residual needs history_space: item")
        if self.als_inputs not in ("none", "item", "only"):
            raise ValueError("als_inputs must be none, item or only")


# Two-tower fields added after configs were hashed in reports, with their defaults.
TWO_TOWER_ADDED: dict[str, object] = {
    "pooling": "mean",
    "history_space": "id",
    "residual": False,
    "softmax": "sampled",
    "attention_heads": 2,
    "item_tokens": "",
    "als_inputs": "none",
    "interests": 2,
}

FEATURE_MODES = ("frozen", "point_in_time")


@dataclass(frozen=True)
class RankerConfig:
    """LambdaMART ranker over two-tower candidates."""

    candidates: int = 100
    train_window_fraction: float = 0.3
    # Newest share of the training window, held out for calibration and diagnostics.
    calibration_fraction: float = 0.2
    num_leaves: int = 31
    learning_rate: float = 0.03
    # A fixed count, not early stopping; scripts/ranker_rounds.py measures the curve.
    n_estimators: int = 80
    min_data_in_leaf: int = 50
    feature_fraction: float = 0.9
    lambda_l2: float = 1.0
    lambdarank_truncation_level: int = 20
    seed: int = 13
    # "frozen": aggregates from a state built at the cutoff. "point_in_time": aggregates
    # and history as the online store holds them at each request.
    features: str = "frozen"

    def __post_init__(self) -> None:
        """Reject an unknown feature mode."""
        if self.features not in FEATURE_MODES:
            raise ValueError(f"ranker.features must be one of {FEATURE_MODES}")


@dataclass(frozen=True)
class DiversityConfig:
    """Category diversification applied to a ranker's order (``ranking.diversity``)."""

    # Each earlier pick from the same category multiplies a candidate's calibrated
    # probability by this; 1.0 leaves the ranker's order unchanged.
    category_decay: float = 1.0
    # Decays for rankers over particular candidate sources, in place of category_decay.
    by_source: dict[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Reject a decay outside (0, 1] or an unknown candidate source."""
        decays = {"category_decay": self.category_decay} | {
            f"by_source.{k}": v for k, v in self.by_source.items()
        }
        for name, decay in decays.items():
            if not 0.0 < decay <= 1.0:
                raise ValueError(f"diversity.{name} must be in (0, 1]")
        unknown = set(self.by_source) - set(CANDIDATE_SOURCES)
        if unknown:
            raise ValueError(f"diversity.by_source has unknown sources {sorted(unknown)}")

    def decay_for(self, source: str) -> float:
        """The decay for a ranker over ``source`` candidates."""
        return self.by_source.get(source, self.category_decay)


@dataclass(frozen=True)
class Gate:
    """A promotion condition on one metric.

    Relative: ``model`` must beat the best of ``baselines`` by ``min_lift``.
    Absolute: with ``max_value`` set, the metric must not exceed it.
    """

    model: str
    metric: str
    baselines: tuple[str, ...] = ()
    min_lift: float = 0.0
    split: str = "test"
    segment: str = "all"
    max_value: float | None = None


@dataclass(frozen=True)
class EvalConfig:
    """Evaluation config; ``hash`` identifies it."""

    labels: LabelConfig = field(default_factory=LabelConfig)
    splits: SplitConfig = field(default_factory=SplitConfig)
    popularity: PopularityConfig = field(default_factory=PopularityConfig)
    evaluation: EvaluationConfig = field(default_factory=EvaluationConfig)
    als: AlsConfig = field(default_factory=AlsConfig)
    two_tower: TwoTowerConfig = field(default_factory=TwoTowerConfig)
    ranker: RankerConfig = field(default_factory=RankerConfig)
    models: tuple[str, ...] = ("random", "global_popularity", "context_popularity")
    gates: tuple[Gate, ...] = ()
    # Optional sections: absent ones are left out of ``hash``, so adding a section
    # never changes the hash of a config that does not use it.
    diversity: DiversityConfig | None = None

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
            als=AlsConfig(**raw.get("als", {})),
            two_tower=TwoTowerConfig(**raw.get("two_tower", {})),
            ranker=RankerConfig(**raw.get("ranker", {})),
            models=tuple(raw.get("models", cls.models)),
            gates=tuple(
                Gate(**{**g, "baselines": tuple(g.get("baselines", ()))})
                for g in raw.get("gates", [])
            ),
            diversity=(
                DiversityConfig(**raw["diversity"]) if raw.get("diversity") is not None else None
            ),
        )

    @classmethod
    def load(cls, path: Path) -> EvalConfig:
        """Read and parse a YAML config file."""
        return cls.from_dict(yaml.safe_load(path.read_text(encoding="utf-8")) or {})

    def to_dict(self) -> dict[str, Any]:
        """Plain JSON-compatible dict (tuples become lists)."""
        return json.loads(json.dumps(asdict(self)))

    def with_overrides(self, overrides: dict[str, Any]) -> EvalConfig:
        """A copy with ``overrides`` merged in; unknown keys raise ``TypeError``."""
        return EvalConfig.from_dict(merge(self.to_dict(), overrides))

    @property
    def hash(self) -> str:
        """First 16 hex chars of the SHA-256 of the canonical JSON form, absent sections
        and later-added fields at their defaults left out, so earlier configs keep their
        hashes."""
        present = {k: v for k, v in asdict(self).items() if v is not None}
        if "diversity" in present and not present["diversity"]["by_source"]:
            present["diversity"] = {"category_decay": present["diversity"]["category_decay"]}
        if "two_tower" in present:
            present["two_tower"] = {
                k: v
                for k, v in present["two_tower"].items()
                if TWO_TOWER_ADDED.get(k, object()) != v
            }
        canonical = json.dumps(present, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
