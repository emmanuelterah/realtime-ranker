"""Tests for publishing artifacts to object storage and pulling them into a server."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import boto3
import pytest
from moto import mock_aws
from prometheus_client import REGISTRY

from ranker.common.artifacts import LATEST, publish
from ranker.common.canary import CanaryError, CanarySpec, Experiments, read_spec
from ranker.common.config import Settings
from ranker.common.schemas import RequestContext
from ranker.serving.app import build_pipeline
from ranker.sync.bucket import Bucket, local_paths
from ranker.sync.canary import BucketTarget, promote, start
from ranker.sync.publish import ChecksumError, publish_popularity, publish_version
from ranker.sync.pull import pull_all, pull_canary, pull_popularity, pull_root


@pytest.fixture(name="bucket")
def fixture_bucket() -> Iterator[Bucket]:
    """An empty bucket in a mocked S3."""
    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket="artifacts")
        yield Bucket(client, "artifacts", "ranker/")


def _version(root: Path, version: str, files: dict[str, str]) -> None:
    """Publish a local version under ``root`` holding ``files`` (name -> text)."""
    tmp = root / f"tmp-{version}"
    tmp.mkdir(parents=True)
    for name, text in files.items():
        (tmp / name).write_text(text, encoding="utf-8")
    publish(tmp, root, version, {"kind": "test"})


def _keys(bucket: Bucket) -> list[str]:
    """Every key in the bucket."""
    listing = bucket.client.list_objects_v2(Bucket=bucket.name)
    return sorted(o["Key"] for o in listing.get("Contents", []))


def test_publish_uploads_each_blob_once_and_moves_the_pointer(
    bucket: Bucket, tmp_path: Path
) -> None:
    """A version's blobs, manifest and pointer are written; blobs another version shares are
    not uploaded again."""
    root = tmp_path / "build"
    _version(root, "v1", {"model.txt": "one", "state.npz": "shared"})
    first = publish_version(bucket, "ranker", root)
    assert (first.version, first.files, first.uploaded) == ("v1", 2, 2)
    assert publish_version(bucket, "ranker", root).uploaded == 0
    _version(root, "v2", {"model.txt": "two", "state.npz": "shared"})
    second = publish_version(bucket, "ranker", root)
    assert second.uploaded == 1 and second.skipped_bytes == len("shared")
    assert bucket.get(bucket.latest_key("ranker")) == b"v2\n"
    assert len([k for k in _keys(bucket) if "/blobs/" in k]) == 3


def test_a_file_that_differs_from_its_manifest_is_not_published(
    bucket: Bucket, tmp_path: Path
) -> None:
    """A local file edited after its manifest was written stops the publish before the
    pointer moves."""
    root = tmp_path / "build"
    _version(root, "v1", {"model.txt": "one"})
    (root / "v1" / "model.txt").write_text("edited", encoding="utf-8")
    with pytest.raises(ChecksumError):
        publish_version(bucket, "ranker", root)
    assert bucket.get(bucket.latest_key("ranker")) is None


def test_a_failed_upload_leaves_the_pointer_where_it_was(
    bucket: Bucket, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If a blob upload fails, ``LATEST`` still names the previous version."""
    root = tmp_path / "build"
    _version(root, "v1", {"model.txt": "one"})
    publish_version(bucket, "ranker", root)
    _version(root, "v2", {"model.txt": "two"})

    def fail(path: Path, sha: str) -> None:
        """Fail like a dropped connection."""
        del path, sha
        raise ConnectionError("upload dropped")

    monkeypatch.setattr(Bucket, "upload", lambda self, path, sha: fail(path, sha))
    with pytest.raises(ConnectionError):
        publish_version(bucket, "ranker", root)
    assert bucket.get(bucket.latest_key("ranker")) == b"v1\n"


def test_pull_assembles_the_version_then_reuses_local_files(bucket: Bucket, tmp_path: Path) -> None:
    """A first pull downloads everything; a second does nothing; a new version copies the
    files it shares from the local one and downloads only the rest."""
    build, server = tmp_path / "build", tmp_path / "server"
    _version(build, "v1", {"model.txt": "one", "state.npz": "shared"})
    publish_version(bucket, "ranker", build)
    first = pull_root(bucket, "ranker", server, keep=3)
    assert (first.result, first.downloaded_bytes, first.reused_bytes) == ("updated", 9, 0)
    assert (server / LATEST).read_text(encoding="utf-8") == "v1\n"
    assert (server / "v1" / "state.npz").read_text(encoding="utf-8") == "shared"
    assert json.loads((server / "v1" / "manifest.json").read_text())["version"] == "v1"
    assert pull_root(bucket, "ranker", server, keep=3).result == "unchanged"
    _version(build, "v2", {"model.txt": "two", "state.npz": "shared"})
    publish_version(bucket, "ranker", build)
    second = pull_root(bucket, "ranker", server, keep=3)
    assert (second.version, second.downloaded_bytes, second.reused_bytes) == ("v2", 3, 6)
    assert (server / LATEST).read_text(encoding="utf-8") == "v2\n"


def test_a_corrupt_blob_leaves_the_server_untouched(bucket: Bucket, tmp_path: Path) -> None:
    """A blob whose content does not match its hash fails the pull: no version directory,
    no partial one, and ``LATEST`` unchanged."""
    build, server = tmp_path / "build", tmp_path / "server"
    _version(build, "v1", {"model.txt": "one"})
    publish_version(bucket, "ranker", build)
    pull_root(bucket, "ranker", server, keep=3)
    _version(build, "v2", {"model.txt": "two"})
    publish_version(bucket, "ranker", build)
    manifest = json.loads((build / "v2" / "manifest.json").read_text())
    bucket.put(bucket.blob_key(manifest["files"]["model.txt"]), b"tampered")
    with pytest.raises(ChecksumError):
        pull_root(bucket, "ranker", server, keep=3)
    assert sorted(p.name for p in server.iterdir()) == ["LATEST", "v1"]
    assert (server / LATEST).read_text(encoding="utf-8") == "v1\n"


def test_a_corrupt_local_copy_is_not_reused(bucket: Bucket, tmp_path: Path) -> None:
    """A local file whose content no longer matches its hash is downloaded again."""
    build, server = tmp_path / "build", tmp_path / "server"
    _version(build, "v1", {"model.txt": "one", "state.npz": "shared"})
    publish_version(bucket, "ranker", build)
    pull_root(bucket, "ranker", server, keep=3)
    (server / "v1" / "state.npz").write_text("corrupt", encoding="utf-8")
    _version(build, "v2", {"model.txt": "two", "state.npz": "shared"})
    publish_version(bucket, "ranker", build)
    pulled = pull_root(bucket, "ranker", server, keep=3)
    assert (pulled.downloaded_bytes, pulled.reused_bytes) == (9, 0)
    assert (server / "v2" / "state.npz").read_text(encoding="utf-8") == "shared"


def test_a_corrupt_latest_version_is_repaired(bucket: Bucket, tmp_path: Path) -> None:
    """An existing version directory is only left alone after its files verify."""
    build, server = tmp_path / "build", tmp_path / "server"
    _version(build, "v1", {"model.txt": "one"})
    publish_version(bucket, "ranker", build)
    pull_root(bucket, "ranker", server, keep=3)
    (server / "v1" / "model.txt").write_text("corrupt", encoding="utf-8")
    pulled = pull_root(bucket, "ranker", server, keep=3)
    assert pulled.result == "updated" and pulled.downloaded_bytes == 3
    assert (server / "v1" / "model.txt").read_text(encoding="utf-8") == "one"


def test_a_corrupt_pinned_version_is_repaired(bucket: Bucket, tmp_path: Path) -> None:
    """A pinned version that no longer verifies is reassembled before the spec is kept."""
    build, server = tmp_path / "build", tmp_path / "server"
    _version(build, "v1", {"model.txt": "one"})
    publish_version(bucket, "ranker", build)
    _version(build, "v2", {"model.txt": "two"})
    publish_version(bucket, "ranker", build, "v2", point_latest=False)
    target = BucketTarget(bucket)
    start(target, CanarySpec("exp", 0.1, {"ranker": "v2"}))
    paths = {"ranker": server / "ranker"}
    spec_path = server / "canary.json"
    pull_canary(bucket, paths, spec_path)
    (paths["ranker"] / "v2" / "model.txt").write_text("corrupt", encoding="utf-8")
    pulled = pull_canary(bucket, paths, spec_path)
    assert pulled.result == "updated" and pulled.downloaded_bytes == 3
    assert (paths["ranker"] / "v2" / "model.txt").read_text(encoding="utf-8") == "two"


def test_malformed_local_manifests_do_not_break_reuse(bucket: Bucket, tmp_path: Path) -> None:
    """A broken local manifest is ignored when looking for reusable blobs."""
    build, server = tmp_path / "build", tmp_path / "server"
    bad = server / "broken"
    bad.mkdir(parents=True)
    (bad / "manifest.json").write_text("{not json", encoding="utf-8")
    (bad / "model.txt").write_text("one", encoding="utf-8")
    _version(build, "v1", {"model.txt": "one"})
    publish_version(bucket, "ranker", build)
    pulled = pull_root(bucket, "ranker", server, keep=3)
    assert pulled.result == "updated" and pulled.downloaded_bytes == 3


def test_old_versions_are_pruned_to_the_kept_count(bucket: Bucket, tmp_path: Path) -> None:
    """With ``keep=2``, pulling a third version deletes the oldest."""
    build, server = tmp_path / "build", tmp_path / "server"
    for version in ("v1", "v2", "v3"):
        _version(build, version, {"model.txt": version})
        publish_version(bucket, "ranker", build)
        pull_root(bucket, "ranker", server, keep=2)
    assert sorted(p.name for p in server.iterdir()) == ["LATEST", "v2", "v3"]


def test_popularity_is_replaced_only_when_its_content_changes(
    bucket: Bucket, tmp_path: Path
) -> None:
    """The popularity file is versioned by content and replaced whole."""
    source, served = tmp_path / "popularity.json", tmp_path / "server" / "popularity.json"
    source.write_text('{"a": 1}', encoding="utf-8")
    published = publish_popularity(bucket, source)
    assert published.version.startswith("popularity-")
    assert pull_popularity(bucket, served).result == "updated"
    assert served.read_text(encoding="utf-8") == '{"a": 1}'
    assert pull_popularity(bucket, served).result == "unchanged"
    source.write_text('{"a": 2}', encoding="utf-8")
    publish_popularity(bucket, source)
    assert pull_popularity(bucket, served).result == "updated"
    assert served.read_text(encoding="utf-8") == '{"a": 2}'


def test_one_broken_kind_does_not_stop_the_others(bucket: Bucket, tmp_path: Path) -> None:
    """A pointer to a missing manifest fails that kind; the rest are pulled or absent."""
    build = tmp_path / "build"
    _version(build, "v1", {"model.txt": "one"})
    publish_version(bucket, "ranker", build)
    bucket.put(bucket.latest_key("retrieval"), b"gone\n")
    kinds = ("popularity", "retrieval", "als", "ranker", "ranker_als")
    paths = {kind: tmp_path / "server" / kind for kind in kinds}
    results = {r.kind: r.result for r in pull_all(bucket, paths, keep=3)}
    assert results == {
        "popularity": "absent",
        "retrieval": "failed",
        "als": "absent",
        "ranker": "updated",
        "ranker_als": "absent",
    }
    labels = {"kind": "retrieval", "result": "failed"}
    assert (REGISTRY.get_sample_value("ranker_sync_pulls_total", labels) or 0) >= 1


def test_pulled_artifacts_serve(
    bucket: Bucket, settings: Settings, retrieval_dir: Path, ranker_dir: Path, tmp_path: Path
) -> None:
    """Real artifacts published and pulled into empty directories load and rank."""
    publish_popularity(bucket, settings.popularity_path)
    publish_version(bucket, "retrieval", retrieval_dir)
    publish_version(bucket, "ranker", ranker_dir)
    served = settings.model_copy(
        update={
            "popularity_path": tmp_path / "s" / "popularity.json",
            "retrieval_dir": tmp_path / "s" / "retrieval",
            "ranker_dir": tmp_path / "s" / "ranker",
            "als_dir": tmp_path / "s" / "als",
            "als_ranker_dir": tmp_path / "s" / "ranker_als",
        }
    )
    results = {r.kind: r.result for r in pull_all(bucket, local_paths(served), keep=3)}
    assert results["ranker"] == results["retrieval"] == results["popularity"] == "updated"
    pipeline = build_pipeline(served)
    assert pipeline.ranker is not None and pipeline.retriever is not None
    assert pipeline.ranker.version == "ranker-test"
    assert pipeline.recommend(RequestContext(), 5, user_id="u_000001").items


def test_a_staged_canary_is_pulled_kept_from_pruning_and_promoted(
    bucket: Bucket, tmp_path: Path
) -> None:
    """A staged version and the spec pinning it are pulled without moving LATEST, survive
    pruning while pinned, and promotion moves LATEST and removes the local spec."""
    build = tmp_path / "build"
    _version(build, "v1", {"model.txt": "one"})
    publish_version(bucket, "ranker", build)
    _version(build, "v2", {"model.txt": "two"})
    publish_version(bucket, "ranker", build, "v2", point_latest=False)
    assert bucket.get(bucket.latest_key("ranker")) == b"v1\n"
    target = BucketTarget(bucket)
    with pytest.raises(CanaryError):
        start(target, CanarySpec("exp", 0.1, {"ranker": "v9"}))
    start(target, CanarySpec("exp", 0.1, {"ranker": "v2"}))
    server = tmp_path / "server"
    paths = {"ranker": server / "ranker"}
    spec_path = server / "canary.json"
    pull_root(bucket, "ranker", paths["ranker"], keep=1)
    pulled = pull_canary(bucket, paths, spec_path)
    assert pulled.result == "updated" and (paths["ranker"] / "v2" / "model.txt").exists()
    assert (paths["ranker"] / LATEST).read_text(encoding="utf-8") == "v1\n"
    assert read_spec(spec_path) == Experiments((CanarySpec("exp", 0.1, {"ranker": "v2"}),))
    assert pull_canary(bucket, paths, spec_path).result == "unchanged"
    _version(build, "v3", {"model.txt": "three"})
    publish_version(bucket, "ranker", build)
    pull_all(bucket, {**paths, "popularity": server / "p.json"}, 1, spec_path)
    assert (paths["ranker"] / "v2").exists() and (paths["ranker"] / "v3").exists()
    assert not (paths["ranker"] / "v1").exists()
    promote(target)
    assert bucket.get(bucket.latest_key("ranker")) == b"v2\n"
    assert pull_canary(bucket, paths, spec_path).result == "updated"
    assert not spec_path.exists()
