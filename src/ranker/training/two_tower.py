"""Two-tower retrieval model: training in PyTorch, inference through ``ranker.retrieval``.

Loss: sampled softmax over in-batch items with logQ correction (Yi et al., 2019),
plus one ANN-mined hard negative per example from ``hard_negative_start_epoch``; or,
with ``softmax: full``, softmax over every item. The user tower pools history by mean,
by learned position weights or with one transformer layer, over item-id embeddings or
over the item tower's own vectors, optionally added back to its output (``pooling``,
``history_space``, ``residual``). The item tower can also take each item's ALS factors
(``als_inputs``).
"""

from __future__ import annotations

import json
import random
from collections import defaultdict
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np
import torch
from torch import nn
from torch.nn import functional as F

from ranker.retrieval.artifact import Histories, RetrievalArtifact, build_hnsw
from ranker.retrieval.tower import (
    UNKNOWN,
    AttentionWeights,
    UserTower,
    UserTowerWeights,
    Vocab,
    l2_normalize,
)
from ranker.training.als import AlsModel, top_k
from ranker.training.config import AlsConfig, TwoTowerConfig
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


def _numpy(t: torch.Tensor) -> np.ndarray:
    """A detached float32 NumPy copy of ``t``."""
    return t.detach().cpu().numpy().astype(np.float32).copy()


class HistoryAttention(nn.Module):
    """One pre-norm transformer layer over padded history, read at position 0."""

    def __init__(self, dim: int, length: int, heads: int) -> None:
        """Position embeddings for ``length`` positions and a ``heads``-head layer of
        width ``dim``."""
        super().__init__()
        self.pos = nn.Parameter(torch.randn(length, dim) * 0.02)
        self.ln1 = nn.LayerNorm(dim)
        self.attn = nn.MultiheadAttention(dim, heads, batch_first=True)
        self.ln2 = nn.LayerNorm(dim)
        self.ff1 = nn.Linear(dim, 2 * dim)
        self.ff2 = nn.Linear(2 * dim, dim)

    def forward(self, vectors: torch.Tensor, mask: torch.Tensor) -> torch.Tensor:
        """The output at the most recent position; ``mask`` is 1 for real history items.
        Rows without history attend to position 0 and must be discarded by the caller."""
        x = vectors + self.pos[: vectors.shape[1]]
        h = self.ln1(x)
        padding = mask == 0
        padding[:, 0] = False
        attended, _ = self.attn(h[:, :1], h, h, key_padding_mask=padding, need_weights=False)
        y = x[:, 0] + attended[:, 0]
        out: torch.Tensor = y + self.ff2(F.relu(self.ff1(self.ln2(y))))
        return out

    def export(self) -> AttentionWeights:
        """The layer as NumPy weights for serving."""
        return AttentionWeights(
            pos=_numpy(self.pos),
            ln1=np.stack([_numpy(self.ln1.weight), _numpy(self.ln1.bias)]),
            w_in=_numpy(self.attn.in_proj_weight.T),
            b_in=_numpy(self.attn.in_proj_bias),
            w_out=_numpy(self.attn.out_proj.weight.T),
            b_out=_numpy(self.attn.out_proj.bias),
            ln2=np.stack([_numpy(self.ln2.weight), _numpy(self.ln2.bias)]),
            w_ff1=_numpy(self.ff1.weight.T),
            b_ff1=_numpy(self.ff1.bias),
            w_ff2=_numpy(self.ff2.weight.T),
            b_ff2=_numpy(self.ff2.bias),
            heads=np.array([self.attn.num_heads], dtype=np.int64),
        )


class TwoTowerNet(nn.Module):
    """User and item towers sharing the item-id embedding."""

    def __init__(
        self,
        cfg: TwoTowerConfig,
        vocabs: Vocabs,
        token_categories: torch.Tensor,
        token_features: torch.Tensor | None = None,
        token_als: torch.Tensor | None = None,
    ) -> None:
        """Create embeddings and MLPs sized from the vocabularies. ``token_categories``,
        ``token_features`` and ``token_als`` are each item token's category, property-token
        indexes and ALS factors, for item-space history; with features, the item tower
        averages their embeddings, and with ALS factors it adds a projection of them."""
        super().__init__()
        self.cfg = cfg
        self.token_categories: torch.Tensor = token_categories
        self.token_features: torch.Tensor | None = token_features
        self.token_als: torch.Tensor | None = token_als
        self.item_emb = nn.Embedding(len(vocabs.items), cfg.id_dim, padding_idx=UNKNOWN)
        self.category_emb = nn.Embedding(len(vocabs.categories), cfg.id_dim)
        self.feature_emb = (
            nn.Embedding(len(vocabs.features), cfg.id_dim, padding_idx=UNKNOWN)
            if token_features is not None
            else None
        )
        self.surface_emb = nn.Embedding(len(vocabs.surfaces), cfg.context_dim)
        self.locale_emb = nn.Embedding(len(vocabs.locales), cfg.context_dim)
        self.device_emb = nn.Embedding(len(vocabs.devices), cfg.context_dim)
        self.als_proj = nn.Linear(token_als.shape[1], cfg.id_dim) if token_als is not None else None
        parts = (
            2
            + (self.feature_emb is not None)
            + (self.als_proj is not None)
            - (cfg.als_inputs == "only")
        )
        inputs = parts * cfg.id_dim
        self.item_mlp = nn.Sequential(
            nn.Linear(inputs, cfg.hidden), nn.ReLU(), nn.Linear(cfg.hidden, cfg.dim)
        )
        pooled_dim = cfg.dim if cfg.history_space == "item" else cfg.id_dim
        self.user_l1 = nn.Linear(pooled_dim + 3 * cfg.context_dim + 1, cfg.hidden)
        self.user_l2 = nn.Linear(cfg.hidden, cfg.dim)
        self.position_logits = (
            nn.Parameter(torch.zeros(cfg.history_len)) if cfg.pooling == "position" else None
        )
        self.residual = nn.Parameter(torch.ones(1)) if cfg.residual else None
        self.attention = (
            HistoryAttention(pooled_dim, cfg.history_len, cfg.attention_heads)
            if cfg.pooling == "attention"
            else None
        )
        many = cfg.pooling == "interests"
        self.interest_queries = (
            nn.Parameter(torch.randn(cfg.interests, pooled_dim) * 0.5) if many else None
        )
        self.interest_positions = (
            nn.Parameter(torch.zeros(cfg.interests, cfg.history_len)) if many else None
        )

    def forward(
        self,
        history: torch.Tensor,
        surface: torch.Tensor,
        locale: torch.Tensor,
        device: torch.Tensor,
    ) -> torch.Tensor:
        """User vectors; the module's default call."""
        return self.users(history, surface, locale, device)

    def items(
        self,
        tokens: torch.Tensor,
        categories: torch.Tensor,
        features: torch.Tensor | None = None,
        als: torch.Tensor | None = None,
    ) -> torch.Tensor:
        """Unit item vectors; ``features`` holds each item's property-token indexes,
        0-padded, and ``als`` its ALS factors, when the tower uses them."""
        parts = [self.category_emb(categories)]
        if self.cfg.als_inputs != "only":
            parts.insert(0, self.item_emb(tokens))
        if self.feature_emb is not None:
            assert features is not None
            mask = (features != UNKNOWN).float().unsqueeze(-1)
            summed = (self.feature_emb(features) * mask).sum(dim=1)
            parts.append(summed / mask.sum(dim=1).clamp(min=1.0))
        if self.als_proj is not None:
            assert als is not None
            parts.append(self.als_proj(als))
        return F.normalize(self.item_mlp(torch.cat(parts, dim=-1)), dim=-1)

    def users(
        self,
        history: torch.Tensor,
        surface: torch.Tensor,
        locale: torch.Tensor,
        device: torch.Tensor,
    ) -> torch.Tensor:
        """Unit user vectors from padded history (most recent first) and context: (batch,
        dim), or (batch, interests, dim) with interests."""
        mask = (history != UNKNOWN).float()
        count = mask.sum(dim=1, keepdim=True)
        if self.cfg.history_space == "item":
            vectors = self.history_table()[history]
        else:
            vectors = self.item_emb(history)
        if self.interest_queries is not None:
            return self._interests(vectors, mask, count, surface, locale, device)
        if self.attention is not None:
            pooled = self.attention(vectors, mask) * (count > 0).float()
        else:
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

    def _interests(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self,
        vectors: torch.Tensor,
        mask: torch.Tensor,
        count: torch.Tensor,
        surface: torch.Tensor,
        locale: torch.Tensor,
        device: torch.Tensor,
    ) -> torch.Tensor:
        """One unit vector per interest: history pooled with each interest's query and
        position weights, then the shared MLP."""
        assert self.interest_queries is not None and self.interest_positions is not None
        length = vectors.shape[1]
        logits = torch.einsum("kd,bld->bkl", self.interest_queries, vectors)
        logits = logits + self.interest_positions[:, :length].unsqueeze(0)
        logits = logits.masked_fill(mask.unsqueeze(1) == 0, -1e9)
        weights = torch.softmax(logits, dim=-1) * mask.unsqueeze(1)
        pooled = torch.einsum("bkl,bld->bkd", weights, vectors)
        context = torch.cat(
            [
                self.surface_emb(surface),
                self.locale_emb(locale),
                self.device_emb(device),
                (count > 0).float(),
            ],
            dim=-1,
        )
        k = pooled.shape[1]
        x = torch.cat([pooled, context.unsqueeze(1).expand(-1, k, -1)], dim=-1)
        out = self.user_l2(F.relu(self.user_l1(x)))
        if self.residual is not None:
            out = out + self.residual * pooled
        return F.normalize(out, dim=-1)

    def history_table(self) -> torch.Tensor:
        """The item tower's unit vector for every item token (row 0, unknown, is zero)."""
        tokens = torch.arange(len(self.token_categories))
        table = self.items(tokens, self.token_categories, self.token_features, self.token_als)
        return table * (tokens != UNKNOWN).float().unsqueeze(-1)

    def export_user_tower(self) -> UserTowerWeights:
        """User-tower weights as float32 NumPy arrays (Linear weights transposed)."""

        a = _numpy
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
            interest_queries=(None if self.interest_queries is None else a(self.interest_queries)),
            interest_positions=(
                None if self.interest_positions is None else a(self.interest_positions)
            ),
            attention=None if self.attention is None else self.attention.export(),
        )


class ItemInputs(NamedTuple):
    """Item-tower inputs for every row of the item table."""

    tokens: torch.Tensor
    categories: torch.Tensor
    features: torch.Tensor | None = None
    als: torch.Tensor | None = None

    def at(
        self, rows: torch.Tensor
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor | None, torch.Tensor | None]:
        """The inputs of the items at ``rows``."""
        features = None if self.features is None else self.features[rows]
        als = None if self.als is None else self.als[rows]
        return self.tokens[rows], self.categories[rows], features, als

    def every(self) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor | None, torch.Tensor | None]:
        """The inputs of every item."""
        return self.tokens, self.categories, self.features, self.als


@dataclass
class Vocabs:
    """Vocabularies fixed at fit time."""

    items: Vocab
    categories: Vocab
    surfaces: Vocab
    locales: Vocab
    devices: Vocab
    features: Vocab = field(default_factory=lambda: Vocab(()))


def build_vocabs(
    events: list[dict[str, Any]],
    categories: dict[str, str],
    item_tokens: dict[str, list[str]] | None = None,
) -> Vocabs:
    """Vocabularies from the training events; categories from the catalog; property
    tokens from ``item_tokens``."""
    features = sorted({t for tokens in (item_tokens or {}).values() for t in tokens})
    return Vocabs(
        features=Vocab(tuple(features)),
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
    item_features: np.ndarray | None = None
    item_als: np.ndarray | None = None


def _item_inputs(
    item_ids: list[str], vocabs: Vocabs, categories: dict[str, str]
) -> tuple[np.ndarray, np.ndarray]:
    """Item-tower token and category indexes for each catalog item."""
    tokens = np.array([vocabs.items.index(i) for i in item_ids], dtype=np.int64)
    cats = np.array([vocabs.categories.index(categories.get(i)) for i in item_ids], dtype=np.int64)
    return tokens, cats


def _feature_matrix(
    ids: list[str], vocabs: Vocabs, item_tokens: dict[str, list[str]]
) -> np.ndarray:
    """Property-token indexes of each item in ``ids``, 0-padded to the longest list."""
    rows = [[vocabs.features.index(t) for t in item_tokens.get(i, [])] for i in ids]
    out = np.zeros((len(ids), max((len(r) for r in rows), default=0)), dtype=np.int64)
    for n, r in enumerate(rows):
        out[n, : len(r)] = r
    return out


def load_item_tokens(path: str) -> dict[str, list[str]]:
    """Item id -> property tokens from ``path``; empty if ``path`` is empty."""
    if not path:
        return {}
    data: dict[str, list[str]] = json.loads(Path(path).read_text(encoding="utf-8"))
    return data


def _als_matrix(ids: list[str], factors: Mapping[str, np.ndarray], scale: float) -> np.ndarray:
    """ALS factors of each item in ``ids`` divided by ``scale``; zeros for items ALS lacks."""
    width = len(next(iter(factors.values())))
    out = np.zeros((len(ids), width), dtype=np.float32)
    for n, i in enumerate(ids):
        if i in factors:
            out[n] = factors[i] / scale
    return out


def als_item_factors(cfg: AlsConfig, events: list[dict[str, Any]]) -> dict[str, np.ndarray]:
    """Item id -> ALS factors, fitted on ``events`` with ``cfg``."""
    model = AlsModel(cfg, _NoFallback())
    model.fit(events, datetime.min)
    return {i: model.item_factors[n] for n, i in enumerate(model.items)}


class _NoFallback:
    """A fallback that is fitted and never asked."""

    def fit(self, events: list[dict[str, Any]], as_of: datetime) -> None:
        """Nothing to fit."""
        del events, as_of


def _token_categories(vocabs: Vocabs, categories: dict[str, str]) -> torch.Tensor:
    """The category index of every item token, 0 for the reserved row."""
    cats = [UNKNOWN] + [vocabs.categories.index(categories.get(t)) for t in vocabs.items.tokens]
    return torch.tensor(cats, dtype=torch.int64)


def best_scores(users: torch.Tensor, items: torch.Tensor) -> torch.Tensor:
    """Inner products of each user with each item, (users, items); a user with several
    interest vectors scores each item by the best of them."""
    if users.dim() == 2:
        return users @ items.T
    return torch.einsum("bkd,md->bkm", users, items).max(dim=1).values


def _mine_hard_negatives(
    net: TwoTowerNet, ex: Examples, items: ItemInputs, cfg: TwoTowerConfig, rng: random.Random
) -> np.ndarray:
    """One hard negative per example: a top-ranked item that is neither target nor history."""
    with torch.no_grad():
        item_vectors = net.items(*items.every()).numpy()
        users = net.users(
            torch.from_numpy(ex.history),
            torch.from_numpy(ex.surface),
            torch.from_numpy(ex.locale),
            torch.from_numpy(ex.device),
        ).numpy()
    if users.ndim != 2:
        raise ValueError("hard negatives are not mined for several user vectors")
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
        cfg, items = self.cfg, self.items
        history, surface, locale, device, target = (c[idx] for c in self.columns)
        users = self.net.users(history, surface, locale, device)
        if cfg.softmax == "full":
            every = self.net.items(*items.every())
            return F.cross_entropy(best_scores(users, every) / cfg.temperature, target)
        positives = self.net.items(*items.at(target))
        logits = best_scores(users, positives) / cfg.temperature
        logits = logits - self.log_q[target].unsqueeze(0)
        same = (target.unsqueeze(0) == target.unsqueeze(1)) & ~torch.eye(
            len(target), dtype=torch.bool
        )
        logits = logits.masked_fill(same, float("-inf"))
        if hard is not None:
            negatives = hard[idx]
            vectors = self.net.items(*items.at(negatives))
            pair = users * (vectors if users.dim() == 2 else vectors.unsqueeze(1))
            pair_scores = pair.sum(-1) if users.dim() == 2 else pair.sum(-1).max(dim=1).values
            hard_logit = pair_scores.unsqueeze(1) / cfg.temperature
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
    als_factors: Mapping[str, np.ndarray] | None = None,
) -> TrainResult:
    """Train on time-sorted positive ``events``; ``item_ids`` is the item table to embed;
    ``als_factors`` (item id -> factors) feeds the item tower when ``cfg.als_inputs`` asks."""
    if cfg.als_inputs != "none" and not als_factors:
        raise ValueError("als_inputs needs ALS item factors")
    item_tokens = load_item_tokens(cfg.item_tokens)
    vocabs = build_vocabs(events, categories, item_tokens)
    ex, finals = build_examples(
        events, vocabs, {i: n for n, i in enumerate(item_ids)}, cfg.history_len
    )
    tok_np, cat_np = _item_inputs(item_ids, vocabs, categories)
    feat_np = _feature_matrix(item_ids, vocabs, item_tokens) if item_tokens else None
    token_features = (
        torch.from_numpy(_feature_matrix(["", *vocabs.items.tokens], vocabs, item_tokens))
        if item_tokens
        else None
    )
    als_np = token_als = None
    if cfg.als_inputs != "none" and als_factors:
        scale = float(np.mean([np.linalg.norm(v) for v in als_factors.values()])) or 1.0
        als_np = _als_matrix(item_ids, als_factors, scale)
        token_als = torch.from_numpy(_als_matrix(["", *vocabs.items.tokens], als_factors, scale))
    items = ItemInputs(
        torch.from_numpy(tok_np),
        torch.from_numpy(cat_np),
        None if feat_np is None else torch.from_numpy(feat_np),
        None if als_np is None else torch.from_numpy(als_np),
    )

    with _deterministic(cfg.threads):
        torch.manual_seed(cfg.seed)
        rng = random.Random(cfg.seed)
        net = TwoTowerNet(
            cfg, vocabs, _token_categories(vocabs, categories), token_features, token_als
        )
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

    return TrainResult(
        trainer.net, vocabs, item_ids, tok_np, cat_np, finals, losses, feat_np, als_np
    )


def to_artifact(
    result: TrainResult, cfg: TwoTowerConfig, version: str, manifest: dict[str, Any]
) -> RetrievalArtifact:
    """Export a trained model as a torch-free retrieval artifact."""
    with torch.no_grad():
        features, als = result.item_features, result.item_als
        vectors = result.net.items(
            torch.from_numpy(result.item_tokens),
            torch.from_numpy(result.item_categories),
            None if features is None else torch.from_numpy(features),
            None if als is None else torch.from_numpy(als),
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
        self,
        cfg: TwoTowerConfig,
        catalog: list[str],
        categories: dict[str, str],
        fallback: Any,
        als: AlsConfig | None = None,
    ) -> None:
        """Embed every ``catalog`` item; ``fallback`` serves requests without usable history;
        ``als`` fits the factors the item tower takes when ``cfg.als_inputs`` asks."""
        self._cfg = cfg
        self._als = als
        self._catalog = sorted(catalog)
        self._categories = categories
        self._fallback = fallback
        self.artifact: RetrievalArtifact | None = None
        self._row: dict[str, int] = {}

    def fit(self, events: list[dict[str, Any]], as_of: datetime) -> None:
        """Train on ``events`` and build the HNSW index."""
        self._fallback.fit(events, as_of)
        factors = None
        if self._cfg.als_inputs != "none":
            assert self._als is not None, "als_inputs needs an ALS config"
            factors = als_item_factors(self._als, events)
        result = train(events, self._catalog, self._categories, self._cfg, factors)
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
        scores = (self.artifact.item_vectors @ np.atleast_2d(vec).T).max(axis=1)
        return [self.artifact.item_ids[i] for i in top_k(scores, k)]

    def score(self, request: EvalRequest, items: list[str]) -> list[float]:
        """Inner products for ``items``; unknown items score -inf."""
        vec = self._vector(request)
        if vec is None or self.artifact is None:
            return self._fallback.score(request, items)
        vectors = self.artifact.item_vectors
        rows = np.atleast_2d(vec)
        return [
            float((rows @ vectors[self._row[i]]).max()) if i in self._row else -np.inf
            for i in items
        ]
