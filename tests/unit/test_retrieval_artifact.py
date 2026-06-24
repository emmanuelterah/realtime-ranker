"""Tests for the retrieval artifact and the NumPy user tower."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from ranker.common.schemas import RequestContext
from ranker.retrieval.artifact import (
    ArtifactError,
    Histories,
    RetrievalArtifact,
    build_hnsw,
    load,
    resolve,
)
from ranker.retrieval.retriever import Retriever
from ranker.retrieval.tower import UserTower, UserTowerWeights, Vocab, l2_normalize


def _artifact(n_items: int = 50, dim: int = 8) -> RetrievalArtifact:
    """A random but valid artifact."""
    rng = np.random.default_rng(1)
    items = Vocab(tuple(f"i{n}" for n in range(n_items)))
    weights = UserTowerWeights(
        item_emb=rng.normal(size=(len(items), 4)).astype(np.float32),
        surface_emb=rng.normal(size=(2, 2)).astype(np.float32),
        locale_emb=rng.normal(size=(2, 2)).astype(np.float32),
        device_emb=rng.normal(size=(2, 2)).astype(np.float32),
        w1=rng.normal(size=(4 + 6 + 1, 16)).astype(np.float32),
        b1=np.zeros(16, dtype=np.float32),
        w2=rng.normal(size=(16, dim)).astype(np.float32),
        b2=np.zeros(dim, dtype=np.float32),
    )
    tower = UserTower(weights, items, Vocab(("home_feed",)), Vocab(("en-US",)), Vocab(("mobile",)))
    vectors = l2_normalize(rng.normal(size=(n_items, dim)))
    return RetrievalArtifact(
        version="v1",
        item_ids=list(items.tokens),
        item_vectors=vectors,
        index=build_hnsw(vectors, 16, 100),
        tower=tower,
        histories=Histories.from_mapping({"u1": [3, 1], "u2": []}),
        manifest={"snapshot_id": "s"},
    )


def test_vocab_reserves_zero() -> None:
    """Known tokens start at 1; unknown and None map to 0."""
    v = Vocab(("a", "b"))
    assert (v.index("a"), v.index("b"), v.index("z"), v.index(None), len(v)) == (1, 2, 0, 0, 3)


def test_histories_roundtrip() -> None:
    """CSR histories return each user's items in order."""
    h = Histories.from_mapping({"b": [5, 6], "a": [1]})
    assert (h.get("a"), h.get("b"), h.get("c")) == ([1], [5, 6], None)


def test_save_load_roundtrip(tmp_path: Path) -> None:
    """A saved artifact loads with identical vectors, histories and search results."""
    art = _artifact()
    directory = art.save(tmp_path)
    assert resolve(tmp_path) == directory
    loaded = load(directory)
    assert np.array_equal(loaded.item_vectors, art.item_vectors)
    assert loaded.histories.get("u1") == [3, 1]
    q = art.tower.forward([3, 1], "home_feed", "en-US", "mobile")
    assert loaded.search(q, 5) == art.search(q, 5)
    assert set(loaded.manifest["files"]) >= {"index.faiss", "item_vectors.npy", "user_tower.npz"}


def test_tampered_file_is_rejected(tmp_path: Path) -> None:
    """Changing any file after save fails the checksum."""
    directory = _artifact().save(tmp_path)
    vectors = directory / "item_vectors.npy"
    vectors.write_bytes(vectors.read_bytes()[:-4] + b"\x00\x00\x00\x00")
    with pytest.raises(ArtifactError, match="checksum"):
        load(directory)


def test_user_vectors_are_unit_length() -> None:
    """The tower output is L2-normalised, with or without history."""
    tower = _artifact().tower
    for history in ([1, 2], []):
        assert np.isclose(np.linalg.norm(tower.forward(history, "home_feed", None, "x")), 1.0)


def test_hnsw_matches_exact_search_on_small_index() -> None:
    """On a small index HNSW returns the exact top 10."""
    art = _artifact(n_items=200)
    q = art.tower.forward([1, 2, 3], "home_feed", "en-US", "mobile")
    exact = np.argsort(-(art.item_vectors @ q), kind="stable")[:10]
    assert art.search(q, 10)[0] == [art.item_ids[i] for i in exact]


def test_retriever_needs_history() -> None:
    """Users with stored history get candidates; others get None."""
    retriever = Retriever(_artifact(), history_len=20)
    ctx = RequestContext()
    hits = retriever.retrieve("u1", ctx, 5)
    assert hits is not None and len(hits) == 5
    assert retriever.retrieve("u2", ctx, 5) is None
    assert retriever.retrieve("ghost", ctx, 5) is None
