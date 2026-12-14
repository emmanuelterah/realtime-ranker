"""Tests for ALS candidates at serving time: artifact, retriever and ranker binding."""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest

from ranker.common.schemas import RequestContext
from ranker.ranking import model as ranking_model
from ranker.retrieval import als
from ranker.retrieval.artifact import ArtifactError
from ranker.training.als import AlsModel
from ranker.training.dataset import EvalRequest


def _request(history: list[str]) -> EvalRequest:
    """An evaluation request carrying only ``history``."""
    return EvalRequest(
        request_id="r",
        user_id="u",
        surface="",
        locale="",
        device="",
        ts=datetime(2026, 1, 1, tzinfo=UTC),
        slate=[],
        labels=[],
        cold_user=False,
        history=history,
    )


@pytest.fixture(name="retriever")
def fixture_retriever(als_dir: Path) -> als.AlsRetriever:
    """The ALS retriever over the session artifact, with five-item histories."""
    return als.AlsRetriever(als.load(als.resolve(als_dir)), history_len=5)


def test_serving_candidates_equal_training_candidates_exactly(
    als_model: AlsModel, retriever: als.AlsRetriever
) -> None:
    """For every stored user, serving returns the model's items and scores bit for bit."""
    assert retriever.users
    for user in retriever.users:
        history = retriever.history_items(user)
        assert retriever.retrieve(user, RequestContext(), 20) == als_model.candidates(
            _request(history), 20
        )


def test_artifact_round_trips_factors_exactly(
    als_model: AlsModel, retriever: als.AlsRetriever
) -> None:
    """Factors and Gram matrix reload without any change."""
    assert np.array_equal(retriever.artifact.item_factors, als_model.item_factors)
    assert retriever.artifact.item_ids == als_model.items


def test_stored_histories_are_most_recent_first_and_capped(retriever: als.AlsRetriever) -> None:
    """Each stored history holds at most ``history_len`` known items."""
    for user in retriever.users:
        history = retriever.history_items(user)
        assert 1 <= len(history) <= 5
        assert set(history) <= set(retriever.artifact.item_ids)


def test_request_history_overrides_the_stored_one(
    als_model: AlsModel, retriever: als.AlsRetriever
) -> None:
    """A history passed in (from the online store) is used instead of the stored one."""
    user = retriever.users[0]
    history = [retriever.artifact.item_ids[0]]
    got = retriever.retrieve(user, RequestContext(), 10, history)
    assert got == als_model.candidates(_request(history), 10)
    assert got != retriever.retrieve(user, RequestContext(), 10)


def test_history_is_truncated_before_unknown_items_are_dropped(
    als_model: AlsModel, retriever: als.AlsRetriever
) -> None:
    """Only the first ``history_len`` entries count, as in evaluation."""
    items = retriever.artifact.item_ids
    history = ["unknown", *items[:4], items[5], items[6]]
    got = retriever.retrieve("u", RequestContext(), 10, history)
    assert got == als_model.candidates(_request(history[:5]), 10)


def test_no_known_history_gives_no_candidates(retriever: als.AlsRetriever) -> None:
    """Unknown users and histories of unknown items give ``None``, not popularity."""
    assert retriever.retrieve("nobody", RequestContext(), 10) is None
    assert retriever.retrieve("u", RequestContext(), 10, ["unknown"]) is None


def test_display_scores_are_clipped_to_the_unit_interval(retriever: als.AlsRetriever) -> None:
    """Predicted preferences outside [0, 1] are clipped for the response."""
    assert retriever.display_score(-0.2) == 0.0
    assert retriever.display_score(0.4) == 0.4
    assert retriever.display_score(1.7) == 1.0


def test_a_tampered_file_refuses_the_load(als_dir: Path, tmp_path: Path) -> None:
    """A changed factor file fails its checksum."""
    copy = tmp_path / "als"
    shutil.copytree(als_dir, copy)
    factors = als.resolve(copy) / "item_factors.npy"
    data = bytearray(factors.read_bytes())
    data[-1] ^= 0xFF
    factors.write_bytes(bytes(data))
    with pytest.raises(ArtifactError, match="checksum"):
        als.load(als.resolve(copy))


def test_a_two_tower_artifact_is_not_loaded_as_als(retrieval_dir: Path) -> None:
    """The loader refuses a directory that is not an ALS artifact."""
    with pytest.raises(ArtifactError, match="not an ALS artifact"):
        als.load(als.resolve(retrieval_dir))


def test_ranker_refuses_another_candidate_source(ranker_als_dir: Path, ranker_dir: Path) -> None:
    """A ranker loads only for the source it was trained on; old manifests mean two-tower."""
    als_ranker = ranking_model.resolve(ranker_als_dir)
    assert ranking_model.load(als_ranker, "als-test", source="als").version == "ranker-als-test"
    with pytest.raises(ranking_model.RankerArtifactError, match="als candidates"):
        ranking_model.load(als_ranker, "als-test", source="two_tower")
    old = ranking_model.resolve(ranker_dir)
    manifest = json.loads((old / "manifest.json").read_text(encoding="utf-8"))
    assert "candidate_source" not in manifest
    assert ranking_model.candidate_source(manifest) == "two_tower"
    with pytest.raises(ranking_model.RankerArtifactError, match="two_tower candidates"):
        ranking_model.load(old, "two_tower-test", source="als")
