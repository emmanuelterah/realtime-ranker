"""Two-tower retrieval model: training in PyTorch, inference through ``ranker.retrieval``.

Loss: sampled softmax over in-batch items with logQ correction (Yi et al., 2019),
plus one ANN-mined hard negative per example from ``hard_negative_start_epoch``.
"""

from __future__ import annotations

import random
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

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

    def __init__(
        self,
        cfg: TwoTowerConfig,
        n_items: int,
        n_categories: int,
        n_surfaces: int,
        n_locales: int,
        n_devices: int,
    ) -> None:
        """Create embeddings and MLPs sized from the vocabularies."""
        super().__init__()
        self.item_emb = nn.Embedding(n_items, cfg.id_dim, padding_idx=UNKNOWN)
        self.category_emb = nn.Embedding(n_categories, cfg.id_dim)
        self.surface_emb = nn.Embedding(n_surfaces, cfg.context_dim)
        self.locale_emb = nn.Embedding(n_locales, cfg.context_dim)
        self.device_emb = nn.Embedding(n_devices, cfg.context_dim)
        self.item_mlp = nn.Sequential(
            nn.Linear(2 * cfg.id_dim, cfg.hidden), nn.ReLU(), nn.Linear(cfg.hidden, cfg.dim)
        )
        self.user_l1 = nn.Linear(cfg.id_dim + 3 * cfg.context_dim + 1, cfg.hidden)
        self.user_l2 = nn.Linear(cfg.hidden, cfg.dim)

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
        """Unit user vectors from padded history and context."""
        mask = (history != UNKNOWN).float()
        count = mask.sum(dim=1, keepdim=True)
        pooled = (self.item_emb(history) * mask.unsqueeze(-1)).sum(dim=1) / count.clamp(min=1.0)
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
        return F.normalize(self.user_l2(F.relu(self.user_l1(x))), dim=-1)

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
        )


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


def _mine_hard_negatives(
    net: TwoTowerNet,
    ex: Examples,
    tokens: torch.Tensor,
    cats: torch.Tensor,
    cfg: TwoTowerConfig,
    rng: random.Random,
) -> np.ndarray:
    """One hard negative per example: a top-ranked item that is neither target nor history."""
    with torch.no_grad():
        items = net.items(tokens, cats).numpy()
        users = net.users(
            torch.from_numpy(ex.history),
            torch.from_numpy(ex.surface),
            torch.from_numpy(ex.locale),
            torch.from_numpy(ex.device),
        ).numpy()
    index = build_hnsw(items, cfg.hnsw_m, cfg.hnsw_ef_construction)
    _, found = index.search(np.ascontiguousarray(users), cfg.hard_negative_pool)
    out = np.empty(len(ex), dtype=np.int64)
    for n in range(len(ex)):
        options = [int(j) for j in found[n] if j >= 0 and j != ex.target[n] and j not in ex.seen[n]]
        out[n] = options[rng.randrange(len(options))] if options else rng.randrange(items.shape[0])
    return out


def train(
    events: list[dict[str, Any]],
    item_ids: list[str],
    categories: dict[str, str],
    cfg: TwoTowerConfig,
) -> TrainResult:
    """Train on time-sorted positive ``events``; ``item_ids`` is the item table to embed."""
    vocabs = build_vocabs(events, categories)
    catalog_row = {i: n for n, i in enumerate(item_ids)}
    ex, finals = build_examples(events, vocabs, catalog_row, cfg.history_len)
    tok_np, cat_np = _item_inputs(item_ids, vocabs, categories)

    prev_threads = torch.get_num_threads()
    prev_det = torch.are_deterministic_algorithms_enabled()
    torch.set_num_threads(cfg.threads)
    torch.use_deterministic_algorithms(True)
    try:
        torch.manual_seed(cfg.seed)
        rng = random.Random(cfg.seed)
        net = TwoTowerNet(
            cfg,
            len(vocabs.items),
            len(vocabs.categories),
            len(vocabs.surfaces),
            len(vocabs.locales),
            len(vocabs.devices),
        )
        opt = torch.optim.Adam(
            net.parameters(), lr=cfg.learning_rate, weight_decay=cfg.weight_decay
        )
        tokens, cats = torch.from_numpy(tok_np), torch.from_numpy(cat_np)

        freq = np.bincount(ex.target, minlength=len(item_ids)).astype(np.float64)
        log_q = torch.from_numpy(np.log(np.maximum(freq, 1.0) / max(len(ex), 1))).float()
        tensors = [
            torch.from_numpy(a) for a in (ex.history, ex.surface, ex.locale, ex.device, ex.target)
        ]

        losses: list[float] = []
        gen = torch.Generator().manual_seed(cfg.seed)
        for epoch in range(cfg.epochs):
            hard = (
                torch.from_numpy(_mine_hard_negatives(net, ex, tokens, cats, cfg, rng))
                if epoch >= cfg.hard_negative_start_epoch and len(ex)
                else None
            )
            order = torch.randperm(len(ex), generator=gen)
            total, batches = 0.0, 0
            for start in range(0, len(ex), cfg.batch_size):
                idx = order[start : start + cfg.batch_size]
                if idx.numel() < 2:
                    continue
                h, s, lo, d, t = (x[idx] for x in tensors)
                u = net.users(h, s, lo, d)
                v = net.items(tokens[t], cats[t])
                logits = u @ v.T / cfg.temperature - log_q[t].unsqueeze(0)
                dup = (t.unsqueeze(0) == t.unsqueeze(1)) & ~torch.eye(len(t), dtype=torch.bool)
                logits = logits.masked_fill(dup, float("-inf"))
                if hard is not None:
                    hn = hard[idx]
                    vh = net.items(tokens[hn], cats[hn])
                    hard_logit = (u * vh).sum(-1, keepdim=True) / cfg.temperature - log_q[
                        hn
                    ].unsqueeze(1)
                    logits = torch.cat([logits, hard_logit], dim=1)
                loss = F.cross_entropy(logits, torch.arange(len(t)))
                opt.zero_grad()
                loss.backward()
                opt.step()
                total += float(loss.detach())
                batches += 1
            losses.append(round(total / max(batches, 1), 6))
    finally:
        torch.set_num_threads(prev_threads)
        torch.use_deterministic_algorithms(prev_det)

    return TrainResult(net, vocabs, item_ids, tok_np, cat_np, finals, losses)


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
