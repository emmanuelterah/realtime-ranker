"""Tests for queued JSON logging."""

from __future__ import annotations

import json
import logging

import pytest

from ranker.common.logging import configure_logging, flush_logging


def test_records_are_written_as_json_off_the_calling_thread(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Records reach stdout as JSON via the queue, with fields and exceptions."""
    log = configure_logging("INFO")
    assert any(type(h).__name__ == "_EnqueueHandler" for h in logging.getLogger().handlers)

    log.info("hello %s", "world", extra={"fields": {"request_id": "r1"}})
    try:
        raise ValueError("boom")
    except ValueError:
        log.exception("failed")
    flush_logging()

    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    with capsys.disabled():
        configure_logging("INFO")
    hello = next(line for line in lines if line["msg"] == "hello world")
    assert hello["request_id"] == "r1"
    failed = next(line for line in lines if line["msg"] == "failed")
    assert "ValueError: boom" in failed["exc"]
