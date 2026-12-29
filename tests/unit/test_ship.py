"""Tests for request-log segments and shipping files to object storage and back."""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import boto3
import pytest
from fastapi.testclient import TestClient
from moto import mock_aws

from ranker.common.config import Settings
from ranker.common.logging import (
    JsonFormatter,
    SegmentHandler,
    configure_logging,
    flush_logging,
    get_logger,
)
from ranker.offline.outcomes import recommend_records
from ranker.offline.promote import serve_logs
from ranker.serving.app import create_app
from ranker.sync.bucket import Bucket
from ranker.sync.lifecycle import apply, current, rule
from ranker.sync.ship import Shipper, finished, pull, run_push


class Clock:
    """A settable clock."""

    def __init__(self, now: float) -> None:
        """Start at ``now`` epoch seconds."""
        self.now = now

    def __call__(self) -> float:
        """The current time."""
        return self.now


@pytest.fixture(name="bucket")
def fixture_bucket() -> Iterator[Bucket]:
    """An empty bucket in a mocked S3."""
    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket="artifacts")
        yield Bucket(client, "artifacts", "ranker/")


def _record(msg: str, request_id: str) -> logging.LogRecord:
    """A log record with message ``msg`` and a ``request_id`` field."""
    record = logging.LogRecord("ranker", logging.INFO, __file__, 1, msg, None, None)
    record.fields = {"request_id": request_id}
    return record


def _write(path: Path, text: str) -> Path:
    """Write ``text`` to ``path``, creating its directory, without newline translation."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return path


def test_segments_hold_only_recommend_records_and_rotate(tmp_path: Path) -> None:
    """Only recommend records are written; a segment finishes by age or size, and on close."""
    clock = Clock(1_766_300_000.0)
    line = len(JsonFormatter().format(_record("recommend", "r1"))) + 1
    handler = SegmentHandler(tmp_path, "api-0", max_age_s=60, max_bytes=2 * line, clock=clock)
    handler.handle(_record("recommend", "r1"))
    handler.handle(_record("model reload refused", "x"))
    assert [p.suffixes[-2:] for p in tmp_path.iterdir()] == [[".jsonl", ".part"]]
    clock.now += 61
    handler.handle(_record("recommend", "r2"))
    for n in range(3, 6):
        handler.handle(_record("recommend", f"r{n}"))
    handler.close()
    assert not list(tmp_path.glob("*.part"))
    segments = sorted(tmp_path.glob("*.jsonl"))
    assert len(segments) == 3 and all(p.name.startswith("api-0-2025") for p in segments)
    ids = [r["request_id"] for r in recommend_records(segments)]
    assert ids == ["r1", "r2", "r3", "r4", "r5"]
    assert [len(list(recommend_records([p]))) for p in segments] == [1, 2, 2]


def test_a_segment_left_open_by_a_killed_process_is_finished_at_start(tmp_path: Path) -> None:
    """Open segments with the same name prefix are finished when the next handler starts."""
    _write(tmp_path / "api-0-20251221T000000000000Z.jsonl.part", '{"msg":"recommend"}\n')
    _write(tmp_path / "api-1-20251221T000000000000Z.jsonl.part", '{"msg":"recommend"}\n')
    SegmentHandler(tmp_path, "api-0").close()
    names = sorted(p.name for p in tmp_path.iterdir())
    assert names == [
        "api-0-20251221T000000000000Z.jsonl",
        "api-1-20251221T000000000000Z.jsonl.part",
    ]


def test_logging_writes_recommend_records_to_segments(tmp_path: Path) -> None:
    """Through the logging queue, recommend records reach a segment, finished on flush."""
    configure_logging("INFO", SegmentHandler(tmp_path, "api-0"))
    try:
        get_logger().info("recommend", extra={"fields": {"request_id": "r1"}})
        get_logger().info("cache miss")
        flush_logging()
    finally:
        configure_logging("INFO")
    (segment,) = tmp_path.glob("*.jsonl")
    assert [r["request_id"] for r in recommend_records([segment])] == ["r1"]


def test_push_ships_finished_files_once_and_deletes_them(bucket: Bucket, tmp_path: Path) -> None:
    """Finished files go under the prefix by relative path; open and hidden files stay; a
    restarted shipper uploads nothing twice."""
    _write(tmp_path / "a.jsonl", "a\n")
    _write(tmp_path / "pod" / "b.jsonl", "b\n")
    _write(tmp_path / "c.jsonl.part", "c\n")
    _write(tmp_path / ".d.jsonl.tmp", "d\n")
    assert [p.name for p in finished(tmp_path, "*.jsonl")] == ["a.jsonl", "b.jsonl"]
    shipper = Shipper(bucket, tmp_path, "logs/serve/", "*.jsonl", delete=False)
    first = shipper.push()
    assert (first.uploaded, first.failed, first.deleted) == (2, 0, 0)
    assert set(bucket.listing("logs/")) == {
        "ranker/logs/serve/a.jsonl",
        "ranker/logs/serve/pod/b.jsonl",
    }
    assert bucket.get("ranker/logs/serve/pod/b.jsonl") == b"b\n"
    restarted = Shipper(bucket, tmp_path, "logs/serve/", "*.jsonl", delete=True)
    second = restarted.push()
    assert (second.uploaded, second.deleted) == (0, 2)
    assert sorted(p.name for p in tmp_path.rglob("*") if p.is_file()) == [
        ".d.jsonl.tmp",
        "c.jsonl.part",
    ]


def test_a_failed_upload_is_kept_and_retried(bucket: Bucket, tmp_path: Path) -> None:
    """A file whose upload fails is neither deleted nor marked shipped, and goes next pass."""
    _write(tmp_path / "a.jsonl", "a\n")
    shipper = Shipper(bucket, tmp_path, "logs/serve/", "*.jsonl", delete=True)
    shipper.push()
    _write(tmp_path / "b.jsonl", "b\n")
    upload = bucket.client.upload_file

    def broken(*args: object, **kwargs: object) -> None:
        """Fail like an unreachable store."""
        del args, kwargs
        raise OSError("down")

    bucket.client.upload_file = broken  # type: ignore[method-assign]
    failed = shipper.push()
    assert (failed.uploaded, failed.failed) == (0, 1) and (tmp_path / "b.jsonl").exists()
    bucket.client.upload_file = upload  # type: ignore[method-assign]
    assert shipper.push().uploaded == 1 and not (tmp_path / "b.jsonl").exists()


def test_pull_fetches_what_is_missing_or_changed_and_honours_the_age(
    bucket: Bucket, tmp_path: Path
) -> None:
    """Pull downloads missing objects, skips same-size local copies, and drops older ones."""
    bucket.put("ranker/logs/serve/a.jsonl", b"a\n")
    bucket.put("ranker/logs/serve/pod/b.jsonl", b"bb\n")
    bucket.put("ranker/logs/other.jsonl", b"x\n")
    dest = tmp_path / "serve"
    assert pull(bucket, "logs/serve/", dest) == 2
    assert (dest / "pod" / "b.jsonl").read_bytes() == b"bb\n"
    assert pull(bucket, "logs/serve/", dest) == 0
    (dest / "a.jsonl").write_bytes(b"truncated-and-longer\n")
    assert pull(bucket, "logs/serve/", dest) == 1
    later = datetime.now(UTC) + timedelta(days=1)
    assert pull(bucket, "logs/serve/", tmp_path / "fresh", later) == 0


def test_pull_skips_keys_that_would_escape_the_destination(
    bucket: Bucket, tmp_path: Path
) -> None:
    """Object keys with traversal components are not written outside the destination."""
    bucket.put("ranker/logs/serve/../escape.jsonl", b"x\n")
    bucket.put("ranker/logs/serve/..\\escape.jsonl", b"x\n")
    bucket.put("ranker/logs/serve/sub/../../escape.jsonl", b"x\n")
    bucket.put("ranker/logs/serve/ok.jsonl", b"ok\n")
    dest = tmp_path / "serve"
    assert pull(bucket, "logs/serve/", dest) == 1
    assert (dest / "ok.jsonl").read_bytes() == b"ok\n"
    assert not (tmp_path / "escape.jsonl").exists()


def test_push_refreshes_the_bucket_listing_before_deleting(
    bucket: Bucket, tmp_path: Path
) -> None:
    """A file removed from the bucket is uploaded again before its local copy is deleted."""
    _write(tmp_path / "a.jsonl", "a\n")
    shipper = Shipper(bucket, tmp_path, "logs/serve/", "*.jsonl", delete=True)
    assert shipper.push().uploaded == 1
    _write(tmp_path / "a.jsonl", "a2\n")
    bucket.delete("ranker/logs/serve/a.jsonl")
    second = shipper.push()
    assert (second.uploaded, second.deleted) == (1, 1)
    assert bucket.get("ranker/logs/serve/a.jsonl") == b"a2\n"


def test_a_stopped_loop_makes_a_last_pass(bucket: Bucket, tmp_path: Path) -> None:
    """After stop is set, the loop pushes once more, so the last segment is shipped."""
    shipper = Shipper(bucket, tmp_path, "logs/serve/", "*.jsonl", delete=True)
    stop = threading.Event()
    _write(tmp_path / "last.jsonl", "z\n")
    stop.set()
    run_push(shipper, 3600, stop)
    assert bucket.get("ranker/logs/serve/last.jsonl") == b"z\n"


def test_serve_log_directories_expand_to_their_files(tmp_path: Path) -> None:
    """A directory argument stands for its ``.jsonl`` files, sorted; files pass through."""
    _write(tmp_path / "d" / "b.jsonl", "")
    _write(tmp_path / "d" / "x" / "a.jsonl", "")
    _write(tmp_path / "d" / "c.txt", "")
    single = _write(tmp_path / "one.jsonl", "")
    got = serve_logs([tmp_path / "d", single])
    assert [p.relative_to(tmp_path).as_posix() for p in got] == [
        "d/b.jsonl",
        "d/x/a.jsonl",
        "one.jsonl",
    ]


def test_the_api_finishes_its_last_segment_on_shutdown(settings: Settings, tmp_path: Path) -> None:
    """Every recommend request is in a finished segment once the app has shut down."""
    serve_dir = tmp_path / "serve"
    cfg = settings.model_copy(update={"serve_log_dir": str(serve_dir)})
    try:
        with TestClient(create_app(cfg)) as client:
            sent = [
                client.post(
                    "/v1/recommend",
                    json={"user_id": f"u_{n:06d}", "k": 5},
                    headers={"X-Request-ID": f"req-{n}"},
                ).headers["x-request-id"]
                for n in range(5)
            ]
    finally:
        configure_logging("INFO")
    assert not list(serve_dir.glob("*.part"))
    assert [r["request_id"] for r in recommend_records(sorted(serve_dir.glob("*.jsonl")))] == sent


def test_gzipped_shipping_round_trips_into_the_job(bucket: Bucket, tmp_path: Path) -> None:
    """With compression, keys end in .gz, the bytes are the same for the same file, and the
    pulled files read back as the original records."""
    local = tmp_path / "serve"
    lines = "".join(f'{{"msg":"recommend","request_id":"r{n}"}}\n' for n in range(50))
    _write(local / "api-0-a.jsonl", lines)
    shipper = Shipper(bucket, local, "logs/serve/", "*.jsonl", delete=False, compress=True)
    assert shipper.push().uploaded == 1
    assert set(bucket.listing("logs/serve/")) == {"ranker/logs/serve/api-0-a.jsonl.gz"}
    first = bucket.get("ranker/logs/serve/api-0-a.jsonl.gz")
    assert first is not None and len(first) < len(lines)
    again = Shipper(
        bucket, tmp_path / "copy", "logs/again/", "*.jsonl", delete=False, compress=True
    )
    _write(tmp_path / "copy" / "api-0-a.jsonl", lines)
    again.push()
    assert bucket.get("ranker/logs/again/api-0-a.jsonl.gz") == first
    assert not list(tmp_path.rglob(".*.gz"))
    pull(bucket, "logs/serve/", tmp_path / "work")
    files = serve_logs([tmp_path / "work"])
    assert [p.name for p in files] == ["api-0-a.jsonl.gz"]
    assert [r["request_id"] for r in recommend_records(files)] == [f"r{n}" for n in range(50)]


def test_lifecycle_rules_replace_their_own_and_keep_others(bucket: Bucket) -> None:
    """Expiry rules are written per prefix, rewritten on the next run, removed when none are
    asked for, and never touch a rule someone else set."""
    other = {"ID": "keep-me", "Filter": {"Prefix": "tmp/"}, "Status": "Enabled"}
    other["Expiration"] = {"Days": 1}
    bucket.client.put_bucket_lifecycle_configuration(
        Bucket=bucket.name, LifecycleConfiguration={"Rules": [other]}
    )
    apply(bucket, {"logs/serve/": 90, "logs/events/": 400})
    rules = {r["ID"]: r for r in current(bucket)}
    assert set(rules) == {"keep-me", "ranker-expire-logs-serve", "ranker-expire-logs-events"}
    assert rules["ranker-expire-logs-serve"]["Filter"] == {"Prefix": "ranker/logs/serve/"}
    assert rules["ranker-expire-logs-serve"]["Expiration"] == {"Days": 90}
    planned = apply(bucket, {"logs/serve/": 30}, dry_run=True)
    assert [r["ID"] for r in planned] == ["keep-me", "ranker-expire-logs-serve"]
    assert len(current(bucket)) == 3
    apply(bucket, {"logs/serve/": 30})
    assert {r["ID"]: r["Expiration"]["Days"] for r in current(bucket)} == {
        "keep-me": 1,
        "ranker-expire-logs-serve": 30,
    }
    bucket.client.delete_bucket_lifecycle(Bucket=bucket.name)
    apply(bucket, {"logs/serve/": 30})
    assert apply(bucket, {}) == [] and current(bucket) == []
    with pytest.raises(ValueError):
        rule(bucket, "logs/serve/", 0)
