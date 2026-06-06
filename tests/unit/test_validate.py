from __future__ import annotations

import json

from ranker.common.schemas import Event
from ranker.ingestion import validate as v


def _raw(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "schema_version": 2,
        "event_id": "e1",
        "event_type": "view",
        "user_id": "u1",
        "item_id": "i1",
        "ts": "2026-05-01T00:00:00Z",
        "context": {"locale": "en-US"},
    }
    base.update(overrides)
    return base


def _reason(result: object) -> str:
    assert isinstance(result, v.Rejection), result
    return result.reason


def test_valid_event_passes() -> None:
    result = v.Validator().parse(json.dumps(_raw()))
    assert isinstance(result, Event)


def test_malformed_payloads() -> None:
    validator = v.Validator()
    assert _reason(validator.parse(b"{not json")) == v.MALFORMED_JSON
    assert _reason(validator.parse(b"[1, 2]")) == v.MALFORMED_JSON
    assert _reason(validator.parse(b"\xff\xfe")) == v.MALFORMED_JSON


def test_schema_version_is_mandatory_and_bounded() -> None:
    validator = v.Validator()
    raw = _raw()
    del raw["schema_version"]
    assert _reason(validator.validate(raw)) == v.MISSING_SCHEMA_VERSION
    assert _reason(validator.validate(_raw(schema_version=3))) == v.UNSUPPORTED_SCHEMA_VERSION
    assert _reason(validator.validate(_raw(schema_version=0))) == v.UNSUPPORTED_SCHEMA_VERSION


def test_v1_is_upgraded() -> None:
    raw = _raw(schema_version=1, context={"surface": "search", "locale": "de-DE"})
    result = v.Validator().validate(raw)
    assert isinstance(result, Event)
    assert result.schema_version == 2
    assert result.surface == "search"
    assert result.context == {"locale": "de-DE"}


def test_impression_contract_has_its_own_reason() -> None:
    raw = _raw(event_type="impression", position=1)
    assert _reason(v.Validator().validate(raw)) == v.IMPRESSION_CONTRACT


def test_other_violations_are_schema_violations() -> None:
    assert _reason(v.Validator().validate(_raw(event_type="hover"))) == v.SCHEMA_VIOLATION
    assert _reason(v.Validator().validate(_raw(user_id=""))) == v.SCHEMA_VIOLATION
    assert _reason(v.Validator().validate(_raw(extra="x"))) == v.SCHEMA_VIOLATION


def test_unknown_items_are_rejected_when_catalog_given() -> None:
    validator = v.Validator(catalog={"i1"})
    assert isinstance(validator.validate(_raw()), Event)
    assert _reason(validator.validate(_raw(item_id="i9"))) == v.UNKNOWN_ITEM


def test_deduplicator_is_bounded() -> None:
    dedupe = v.Deduplicator(max_size=2)
    assert not dedupe.seen("a")
    assert dedupe.seen("a")
    assert not dedupe.seen("b")
    assert not dedupe.seen("c")  # evicts "a"
    assert not dedupe.seen("a")
