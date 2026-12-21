"""Two-tower retrieval model: training in PyTorch, inference through ``ranker.retrieval``.

Loss: sampled softmax over in-batch items with logQ correction (Yi et al., 2019),
plus one ANN-mined hard negative per example from ``hard_negative_start_epoch``; or,
with ``softmax: full``, softmax over every item. The user tower pools history by mean
or by learned position weights, over item-id embeddings or over the item tower's own
vectors, optionally added back to its output (``pooling``, ``history_space``,
``residual``).
"""

from __future__ import annotations

import random
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, NamedTuple

import numpy as np
import torch
from torch import nn
from torch.nn import functional as F

from ranker.retrieval.artifact import Histories, RetrievalArtifact, build_hnsw
from ranker.retrieval.tower import UNKNOWN, UserTower, UserTowerWeights, Vocab, l2_normalize
from ranker.training.als import top_k
from ranker.training.config import TwoTowerConfig
from ranker.training.dataset import EvalRequest


@dataclass
class Examples:
    """Training examples as padded arrays."""

    history: np.ndarray  # (n, history_len) tower item indexes, 0-padded
    surface: np.ndarray
    locale: np.ndarray
    device: np.ndarray
    target: np.ndarray  # catalog row of the positive item
    seen: list[set[int]] = field(default_factory=list)  # catalog rows already in history

    def __len__(self) -> int:
        """Number of examples."""
        return int(self.target.shape[0])


class TwoTowerNet(nn.Module):
    """User and item towers sharing the item-id embedding."""

    def __init__(self, cfg: TwoTowerConfig, vocabs: Vocabs, token_categories: torch.Tensor) -> None:
        """Create embeddings and MLPs sized from the vocabularies; ``token_categories`` is
        the category index of each item token, for item-space history."""
        super().__init__()
        self.cfg = cfg
        self.token_categories: torch.Tensor = token_categories
        self.item_emb = nn.Embedding(len(vocabs.items), cfg.id_dim, padding_idx=UNKNOWN)
        self.category_emb = nn.Embedding(len(vocabs.categories), cfg.id_dim)
        self.surface_emb = nn.Embedding(len(vocabs.surfaces), cfg.context_dim)
        self.locale_emb = nn.Embedding(len(vocabs.locales), cfg.context_dim)
        self.device_emb = nn.Embedding(len(vocabs.devices), cfg.context_dim)
        self.item_mlp = nn.Sequential(
            nn.Linear(2 * cfg.id_dim, cfg.hidden), nn.ReLU(), nn.Linear(cfg.hidden, cfg.dim)
        )
        pooled_dim = cfg.dim if cfg.history_space == "item" else cfg.id_dim
        self.user_l1 = nn.Linear(pooled_dim + 3 * cfg.context_dim + 1, cfg.hidden)
        self.user_l2 = nn.Linear(cfg.hidden, cfg.dim)
        self.position_logits = (
            nn.Parameter(torch.zeros(cfg.history_len)) if cfg.pooling == "position" else None
        )
        self.residual = nn.Parameter(torch.ones(1)) if cfg.residual else None

    def forward(
        self,
        history: torch.Tensor,
        surface: torch.Tensor,
        locale: torch.Tensor,
        device: torch.Tensor,
    ) -> torch.Tensor:
        """User vectors; the module's default call."""
        return self.users(history, surface, locale, device)

    def items(self, tokens: torch.Tensor, categories: torch.Tensor) -> torch.Tensor:
        """Unit item vectors."""
        x = torch.cat([self.item_emb(tokens), self.category_emb(categories)], dim=-1)
        return F.normalize(self.item_mlp(x), dim=-1)

    def users(
        self,
        history: torch.Tensor,
        surface: torch.Tensor,
        locale: torch.Tensor,
        device: torch.Tensor,
    ) -> torch.Tensor:
        """Unit user vectors from padded history (most recent first) and context."""
        mask = (history != UNKNOWN).float()
        count = mask.sum(dim=1, keepdim=True)
        if self.cfg.history_space == "item":
            vectors = self.history_table()[history]
        else:
            vectors = self.item_emb(history)
        if self.position_logits is not None:
            logits = self.position_logits[: history.shape[1]].unsqueeze(0).expand_as(mask)
            weights = torch.softmax(logits.masked_fill(mask == 0, -1e9), dim=1) * mask
        else:
            weights = mask / count.clamp(min=1.0)
        pooled = (vectors * weights.unsqueeze(-1)).sum(dim=1)
        x = torch.cat(
            [
                pooled,
                self.surface_emb(surface),
                self.locale_emb(locale),
                self.device_emb(device),
                (count > 0).float(),
            ],
            dim=-1,
        )
        out = self.user_l2(F.relu(self.user_l1(x)))
        if self.residual is not None:
            out = out + self.residual * pooled
        return F.normalize(out, dim=-1)

    def history_table(self) -> torch.Tensor:
        """The item tower's unit vector for every item token (row 0, unknown, is zero)."""
        tokens = torch.arange(len(self.token_categories))
        table = self.items(tokens, self.token_categories)
        return table * (tokens != UNKNOWN).float().unsqueeze(-1)

    def export_user_tower(self) -> UserTowerWeights:
        """User-tower weights as float32 NumPy arrays (Linear weights transposed)."""

        def a(t: torch.Tensor) -> np.ndarray:
            """Detached float32 copy."""
            return t.detach().cpu().numpy().astype(np.float32).copy()

        return UserTowerWeights(
            item_emb=a(self.item_emb.weight),
            surface_emb=a(self.surface_emb.weight),
            locale_emb=a(self.locale_emb.weight),
            device_emb=a(self.device_emb.weight),
            w1=a(self.user_l1.weight.T),
            b1=a(self.user_l1.bias),
            w2=a(self.user_l2.weight.T),
            b2=a(self.user_l2.bias),
            position_logits=None if self.position_logits is None else a(self.position_logits),
            history_vectors=(a(self.history_table()) if self.cfg.history_space == "item" else None),
            residual=None if self.residual is None else a(self.residual),
        )


class ItemInputs(NamedTuple):
    """Item-tower inputs for every row of the item table."""

    tokens: torch.Tensor
    categories: torch.Tensor


@dataclass
class Vocabs:
    """Vocabularies fixed at fit time."""

    items: Vocab
    categories: Vocab
    surfaces: Vocab
    locales: Vocab
    devices: Vocab


def build_vocabs(events: list[dict[str, Any]], categories: dict[str, str]) -> Vocabs:
    """Vocabularies from the training events; categories from the catalog."""
    return Vocabs(
        items=Vocab(tuple(sorted({e["item_id"] for e in events}))),
        categories=Vocab(tuple(sorted(set(categories.values())))),
        surfaces=Vocab(tuple(sorted({e["surface"] for e in events if e.get("surface")}))),
        locales=Vocab(
            tuple(sorted({e["context"]["locale"] for e in events if "locale" in e["context"]}))
        ),
        devices=Vocab(
            tuple(sorted({e["context"]["device"] for e in events if "device" in e["context"]}))
        ),
    )


def build_examples(
    events: list[dict[str, Any]], vocabs: Vocabs, catalog_row: dict[str, int], history_len: int
) -> tuple[Examples, dict[str, list[int]]]:
    """One example per positive event, with the user's earlier items as history.

    Events must be sorted by time. Returns the examples and each user's final
    history (tower item indexes, most recent first).
    """
    recent: dict[str, list[str]] = defaultdict(list)
    rows: list[tuple[list[int], int, int, int, int, set[int]]] = []
    for e in events:
        past = recent[e["user_id"]]
        target = e["item_id"]
        if not past or past[0] != target:
            ctx = e["context"]
            rows.append(
                (
                    [vocabs.items.index(i) for i in past[:history_len]],
                    vocabs.surfaces.index(e.get("surface")),
                    vocabs.locales.index(ctx.get("locale")),
                    vocabs.devices.index(ctx.get("device")),
                    catalog_row[target],
                    {catalog_row[i] for i in past[:history_len]},
                )
            )
        past.insert(0, target)
        del past[history_len:]

    history = np.zeros((len(rows), history_len), dtype=np.int64)
    for n, r in enumerate(rows):
        history[n, : len(r[0])] = r[0]
    examples = Examples(
        history=history,
        surface=np.array([r[1] for r in rows], dtype=np.int64),
        locale=np.array([r[2] for r in rows], dtype=np.int64),
        device=np.array([r[3] for r in rows], dtype=np.int64),
        target=np.array([r[4] for r in rows], dtype=np.int64),
        seen=[r[5] for r in rows],
    )
    finals = {u: [vocabs.items.index(i) for i in past] for u, past in recent.items()}
    return examples, finals


@dataclass
class TrainResult:
    """A trained network plus what inference needs."""

    net: TwoTowerNet
    vocabs: Vocabs
    item_ids: list[str]
    item_tokens: np.ndarray
    item_categories: np.ndarray
    histories: dict[str, list[int]]
    losses: list[float]


def _item_inputs(
    item_ids: list[str], vocabs: Vocabs, categories: dict[str, str]
) -> tuple[np.ndarray, np.ndarray]:
    """Item-tower token and category indexes for each catalog item."""
    tokens = np.array([vocabs.items.index(i) for i in item_ids], dtype=np.int64)
    cats = np.array([vocabs.categories.index(categories.get(i)) for i in item_ids], dtype=np.int64)
    return tokens, cats


def _token_categories(vocabs: Vocabs, categories: dict[str, str]) -> torch.Tensor:
    """The category index of every item token, 0 for the reserved row."""
    cats = [UNKNOWN] + [vocabs.categories.index(categories.get(t)) for t in vocabs.items.tokens]
    return torch.tensor(cats, dtype=torch.int64)


def _mine_hard_negatives(
    net: TwoTowerNet, ex: Examples, items: ItemInputs, cfg: TwoTowerConfig, rng: random.Random
) -> np.ndarray:
    """One hard negative per example: a top-ranked item that is neither target nor history."""
    with torch.no_grad():
        item_vectors = net.items(items.tokens, items.categories).numpy()
        users = net.users(
            torch.from_numpy(ex.history),
            torch.from_numpy(ex.surface),
            torch.from_numpy(ex.locale),
            torch.from_numpy(ex.device),
        ).numpy()
    index = build_hnsw(item_vectors, cfg.hnsw_m, cfg.hnsw_ef_construction)
    _, found = index.search(np.ascontiguousarray(users), cfg.hard_negative_pool)
    out = np.empty(len(ex), dtype=np.int64)
    for n in range(len(ex)):
        options = [int(j) for j in found[n] if j >= 0 and j != ex.target[n] and j not in ex.seen[n]]
        out[n] = (
            options[rng.randrange(len(options))]
            if options
            else rng.randrange(item_vectors.shape[0])
        )
    return out


@contextmanager
def _deterministic(threads: int) -> Iterator[None]:
    """Run torch single-config and deterministic, restoring the previous settings after."""
    prev_threads = torch.get_num_threads()
    prev_det = torch.are_deterministic_algorithms_enabled()
    torch.set_num_threads(threads)
    torch.use_deterministic_algorithms(True)
    try:
        yield
    finally:
        torch.set_num_threads(prev_threads)
        torch.use_deterministic_algorithms(prev_det)


class _Trainer:
    """Optimisation state for one training run."""

    def __init__(
        self, net: TwoTowerNet, ex: Examples, items: ItemInputs, cfg: TwoTowerConfig
    ) -> None:
        """Prepare tensors, the optimiser and the logQ correction."""
        self.net = net
        self.ex = ex
        self.items = items
        self.cfg = cfg
        self.opt = torch.optim.Adam(
            net.parameters(), lr=cfg.learning_rate, weight_decay=cfg.weight_decay
        )
        freq = np.bincount(ex.target, minlength=len(items.tokens)).astype(np.float64)
        self.log_q = torch.from_numpy(np.log(np.maximum(freq, 1.0) / max(len(ex), 1))).float()
        self.columns = [
            torch.from_numpy(a) for a in (ex.history, ex.surface, ex.locale, ex.device, ex.target)
        ]

    def batch_loss(self, idx: torch.Tensor, hard: torch.Tensor | None) -> torch.Tensor:
        """Sampled-softmax (or full-softmax) loss for the examples at ``idx``."""
        cfg, tokens, cats = self.cfg, self.items.tokens, self.items.categories
        history, surface, locale, device, target = (c[idx] for c in self.columns)
        users = self.net.users(history, surface, locale, device)
        if cfg.softmax == "full":
            every = self.net.items(tokens, cats)
            return F.cross_entropy(users @ every.T / cfg.temperature, target)
        positives = self.net.items(tokens[target], cats[target])
        logits = users @ positives.T / cfg.temperature - self.log_q[target].unsqueeze(0)
        same = (target.unsqueeze(0) == target.unsqueeze(1)) & ~torch.eye(
            len(target), dtype=torch.bool
        )
        logits = logits.masked_fill(same, float("-inf"))
        if hard is not None:
            negatives = hard[idx]
            vectors = self.net.items(tokens[negatives], cats[negatives])
            hard_logit = (users * vectors).sum(-1, keepdim=True) / cfg.temperature
            logits = torch.cat([logits, hard_logit - self.log_q[negatives].unsqueeze(1)], dim=1)
        return F.cross_entropy(logits, torch.arange(len(target)))

    def epoch(self, order: torch.Tensor, hard: torch.Tensor | None) -> float:
        """One pass over the examples in ``order``; returns the mean batch loss."""
        total, batches = 0.0, 0
        for start in range(0, len(self.ex), self.cfg.batch_size):
            idx = order[start : start + self.cfg.batch_size]
            if idx.numel() < 2:
                continue
            loss = self.batch_loss(idx, hard)
            self.opt.zero_grad()
            loss.backward()
            self.opt.step()
            total += float(loss.detach())
            batches += 1
        return round(total / max(batches, 1), 6)


def train(
    events: list[dict[str, Any]],
    item_ids: list[str],
    categories: dict[str, str],
    cfg: TwoTowerConfig,
) -> TrainResult:
    """Train on time-sorted positive ``events``; ``item_ids`` is the item table to embed."""
    vocabs = build_vocabs(events, categories)
    ex, finals = build_examples(
        events, vocabs, {i: n for n, i in enumerate(item_ids)}, cfg.history_len
    )
    tok_np, cat_np = _item_inputs(item_ids, vocabs, categories)
    items = ItemInputs(torch.from_numpy(tok_np), torch.from_numpy(cat_np))

    with _deterministic(cfg.threads):
        torch.manual_seed(cfg.seed)
        rng = random.Random(cfg.seed)
        net = TwoTowerNet(cfg, vocabs, _token_categories(vocabs, categories))
        trainer = _Trainer(net, ex, items, cfg)
        gen = torch.Generator().manual_seed(cfg.seed)
        losses: list[float] = []
        for epoch in range(cfg.epochs):
            hard = (
                torch.from_numpy(_mine_hard_negatives(trainer.net, ex, items, cfg, rng))
                if epoch >= cfg.hard_negative_start_epoch and len(ex)
                else None
            )
            losses.append(trainer.epoch(torch.randperm(len(ex), generator=gen), hard))

    return TrainResult(trainer.net, vocabs, item_ids, tok_np, cat_np, finals, losses)


def to_artifact(
    result: TrainResult, cfg: TwoTowerConfig, version: str, manifest: dict[str, Any]
) -> RetrievalArtifact:
    """Export a trained model as a torch-free retrieval artifact."""
    with torch.no_grad():
        vectors = result.net.items(
            torch.from_numpy(result.item_tokens), torch.from_numpy(result.item_categories)
        ).numpy()
    vectors = l2_normalize(vectors)
    index = build_hnsw(vectors, cfg.hnsw_m, cfg.hnsw_ef_construction)
    index.hnsw.efSearch = cfg.hnsw_ef_search
    v = result.vocabs
    tower = UserTower(result.net.export_user_tower(), v.items, v.surfaces, v.locales, v.devices)
    return RetrievalArtifact(
        version=version,
        item_ids=list(result.item_ids),
        item_vectors=vectors,
        index=index,
        tower=tower,
        histories=Histories.from_mapping(result.histories),
        manifest={**manifest, "losses": result.losses, "torch": torch.__version__},
    )


class TwoTowerModel:
    """Two-tower retrieval behind the evaluation ``Model`` interface."""

    name = "two_tower"

    def __init__(
        self, cfg: TwoTowerConfig, catalog: list[str], categories: dict[str, str], fallback: Any
    ) -> None:
        """Embed every ``catalog`` item; ``fallback`` serves requests without usable history."""
        self._cfg = cfg
        self._catalog = sorted(catalog)
        self._categories = categories
        self._fallback = fallback
        self.artifact: RetrievalArtifact | None = None
        self._row: dict[str, int] = {}

    def fit(self, events: list[dict[str, Any]], as_of: datetime) -> None:
        """Train on ``events`` and build the HNSW index."""
        self._fallback.fit(events, as_of)
        result = train(events, self._catalog, self._categories, self._cfg)
        self.artifact = to_artifact(result, self._cfg, f"two_tower@{as_of.isoformat()}", {})
        self._row = {i: n for n, i in enumerate(self.artifact.item_ids)}

    def _vector(self, request: EvalRequest) -> np.ndarray | None:
        """User vector from the request's history, or ``None`` if none is usable."""
        assert self.artifact is not None, "fit() first"
        tower = self.artifact.tower
        history = tower.encode_history(request.history)[: self._cfg.history_len]
        if not history:
            return None
        return tower.forward(history, request.surface, request.locale, request.device)

    def candidates(self, request: EvalRequest, n: int) -> list[tuple[str, float]] | None:
        """Top ``n`` (item, cosine) from the HNSW index; ``None`` without usable history."""
        vec = self._vector(request)
        if vec is None or self.artifact is None:
            return None
        items, scores = self.artifact.search(vec, n)
        return list(zip(items, scores, strict=True))

    def rank(self, request: EvalRequest, k: int) -> list[str]:
        """Top ``k`` items from the HNSW index."""
        vec = self._vector(request)
        if vec is None or self.artifact is None:
            return self._fallback.rank(request, k)
        return self.artifact.search(vec, k)[0]

    def exact_rank(self, request: EvalRequest, k: int) -> list[str] | None:
        """Top ``k`` by exhaustive search, for measuring index recall; ``None`` on fallback."""
        vec = self._vector(request)
        if vec is None or self.artifact is None:
            return None
        return [self.artifact.item_ids[i] for i in top_k(self.artifact.item_vectors @ vec, k)]

    def score(self, request: EvalRequest, items: list[str]) -> list[float]:
        """Inner products for ``items``; unknown items score -inf."""
        vec = self._vector(request)
        if vec is None or self.artifact is None:
            return self._fallback.score(request, items)
        vectors = self.artifact.item_vectors
        return [float(vectors[self._row[i]] @ vec) if i in self._row else -np.inf for i in items]
