import hashlib
import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from ingestion_helpers import body, event

from app.modules.ingestion.errors import IngestionError
from app.modules.ingestion.validation import (
    EVENT_TYPES,
    IngestionLimits,
    canonical_json,
    validate_batch,
)


@pytest.mark.parametrize(
    ("event_class", "event_type"),
    [
        (event_class, event_type)
        for event_class, types in EVENT_TYPES.items()
        for event_type in types
    ],
)
def test_v1_taxonomy(event_class, event_type) -> None:
    validated = validate_batch(body(event(event_class=event_class, event_type=event_type)), "key")
    assert validated.events[0].event_class == event_class
    assert validated.events[0].occurred_at == datetime(2026, 11, 12, 8, 30, tzinfo=UTC)


@pytest.mark.parametrize(
    "changes",
    [
        {"event_class": "unknown"},
        {"event_class": []},
        {"event_type": "network.dns.query"},
        {"event_type": "process.unknown"},
        {"event_type": None},
        {"schema_version": "2.0"},
        {"schema_version": 1.0},
        {"payload": []},
        {"payload": None},
        {"external_event_id": ""},
        {"external_event_id": 123},
        {"external_event_id": "a" * 256},
        {"organization_id": "client-owned"},
        {"source_id": "client-owned"},
        {"received_at": "2026-11-12T00:00:00Z"},
        {"severity": "critical"},
        {"extra": "secret"},
    ],
)
def test_strict_event_validation(changes) -> None:
    with pytest.raises(IngestionError) as error:
        validate_batch(body(event(**changes)), "key")
    assert error.value.code == "EVENT_BATCH_INVALID"
    assert error.value.issues[0].index == 0


@pytest.mark.parametrize(
    "field",
    ["schema_version", "external_event_id", "event_class", "event_type", "occurred_at", "payload"],
)
def test_missing_envelope_fields(field) -> None:
    item = event()
    del item[field]
    with pytest.raises(IngestionError, match="EVENT_BATCH_INVALID"):
        validate_batch(body(item), "key")


@pytest.mark.parametrize(
    "timestamp",
    [
        None,
        123,
        "",
        "2026-11-12T08:30:00",
        "2026-11-12",
        "2026-11-12 08:30:00Z",
        "2026-02-30T08:30:00Z",
        "2026-11-12T08:30:00+25:00",
        "2026-11-12T08:30:00+01:99",
        "2026-11-12T24:00:00Z",
    ],
)
def test_timestamp_rejection(timestamp) -> None:
    with pytest.raises(IngestionError) as error:
        validate_batch(body(event(occurred_at=timestamp)), "key")
    assert error.value.issues[0].path == "occurred_at"


def test_canonical_hashes_and_utc_normalization() -> None:
    first = event(occurred_at="2026-11-12T16:30:00.1234000+08:00", payload={"z": "café", "a": 1})
    second = dict(
        reversed(
            list(
                event(
                    occurred_at="2026-11-12T08:30:00.1234Z", payload={"a": 1, "z": "café"}
                ).items()
            )
        )
    )
    left = validate_batch(body(first), "key")
    right = validate_batch(canonical_json({"events": [second]}), "key")
    assert left.request_hash == right.request_hash
    assert left.events[0].payload_hash == right.events[0].payload_hash
    expected = (
        b'{"event_class":"process","event_type":"process.started",'
        b'"external_event_id":"event-1","occurred_at":"2026-11-12T08:30:00.1234Z",'
        b'"payload":{"a":1,"z":"caf\xc3\xa9"},"schema_version":"1.0"}'
    )
    assert left.events[0].canonical == expected
    assert left.events[0].payload_hash == hashlib.sha256(expected).digest()
    assert left.request_hash == hashlib.sha256(b'{"events":[' + expected + b"]}").digest()


def test_submicrosecond_precision_is_preserved_in_raw_envelope_and_hash() -> None:
    first = validate_batch(body(event(occurred_at="2026-11-12T16:30:00.123456789+08:00")), "key")
    second = validate_batch(body(event(occurred_at="2026-11-12T08:30:00.123456788Z")), "key")
    assert first.events[0].envelope()["occurred_at"] == "2026-11-12T08:30:00.123456789Z"
    assert first.events[0].payload_hash != second.events[0].payload_hash
    assert first.events[0].occurred_at == second.events[0].occurred_at


@pytest.mark.parametrize("key", ["", "a" * 129, "contains space", "\n", "café", None, 1])
def test_invalid_idempotency_keys(key) -> None:
    with pytest.raises(IngestionError, match="EVENT_BATCH_INVALID"):
        validate_batch(body(event()), key)


def test_idempotency_key_boundaries_and_immutable_validation() -> None:
    for key in ("!", "~" * 128):
        validated = validate_batch(body(event()), key)
        envelope = validated.events[0].envelope()
        envelope["payload"]["pid"] = 999
        assert validated.events[0].envelope()["payload"]["pid"] == 42


@pytest.mark.parametrize(
    "document",
    [
        [],
        {},
        {"events": []},
        {"events": {}},
        {"events": [None]},
        {"events": [event()], "organization_id": "spoof"},
    ],
)
def test_batch_structure(document) -> None:
    with pytest.raises(IngestionError, match="EVENT_BATCH_INVALID"):
        validate_batch(json.dumps(document).encode(), "key")


def test_repeated_event_id_in_one_request_is_invalid_even_when_identical() -> None:
    with pytest.raises(IngestionError) as error:
        validate_batch(body(event(), event()), "key")
    assert error.value.issues[0].index == 1
    assert error.value.issues[0].code == "EVENT_ID_REPEATED"


@pytest.mark.parametrize("wire", [b"{", b"\xff", b'{"events":[NaN]}', b'{"events":[Infinity]}'])
def test_invalid_json(wire) -> None:
    with pytest.raises(IngestionError, match="MALFORMED_JSON"):
        validate_batch(wire, "key")


def test_nonfinite_values_and_safe_errors() -> None:
    wire = body(event(payload={"secret": "DO_NOT_ECHO", "number": 1})).replace(
        b'"number": 1', b'"number": 1e999'
    )
    with pytest.raises(IngestionError) as error:
        validate_batch(wire, "key")
    assert error.value.code == "EVENT_BATCH_INVALID"
    assert "DO_NOT_ECHO" not in str(error.value) + repr(error.value.issues)


def test_default_batch_count_boundary() -> None:
    validate_batch(body(*(event(str(i)) for i in range(100))), "key")
    with pytest.raises(IngestionError, match="REQUEST_TOO_LARGE"):
        validate_batch(body(*(event(str(i)) for i in range(101))), "key")


def test_actual_request_byte_boundary_including_whitespace() -> None:
    wire = body(event())
    limits = replace(IngestionLimits(), max_body_bytes=len(wire))
    validate_batch(wire, "key", limits)
    with pytest.raises(IngestionError, match="REQUEST_TOO_LARGE"):
        validate_batch(wire + b" ", "key", limits)


def test_default_request_size_boundary() -> None:
    wire = body(event())
    at_limit = wire + b" " * (1024 * 1024 - len(wire))
    validate_batch(at_limit, "key")
    with pytest.raises(IngestionError, match="REQUEST_TOO_LARGE"):
        validate_batch(at_limit + b" ", "key")


def test_payload_size_boundary_in_utf8_bytes() -> None:
    item = event(payload={"value": "é" * 100})
    exact = len(canonical_json(item["payload"]))
    limits = replace(IngestionLimits(), max_payload_bytes=exact)
    validate_batch(body(item), "key", limits)
    with pytest.raises(IngestionError, match="REQUEST_TOO_LARGE"):
        validate_batch(body(item), "key", replace(limits, max_payload_bytes=exact - 1))


def test_default_serialized_event_size_boundary() -> None:
    item = event(payload={"value": ""})
    item["payload"]["value"] = "a" * (256 * 1024 - len(canonical_json(item)))
    assert len(canonical_json(item)) == 256 * 1024
    validate_batch(body(item), "key")
    item["payload"]["value"] += "a"
    with pytest.raises(IngestionError, match="REQUEST_TOO_LARGE"):
        validate_batch(body(item), "key")


def test_hash_includes_event_order_and_all_envelope_content() -> None:
    first = validate_batch(body(event("a"), event("b")), "key")
    reverse = validate_batch(body(event("b"), event("a")), "key")
    assert first.request_hash != reverse.request_hash
    assert first.events[0].payload_hash == reverse.events[1].payload_hash


def test_taxonomy_matches_published_machine_readable_contract() -> None:
    contracts = Path(__file__).resolve().parents[2] / "docs/contracts"
    schema = json.loads((contracts / "event-v1.schema.json").read_text())
    expected = {}
    for name in ("authenticationEvent", "processEvent", "networkEvent"):
        properties = schema["$defs"][name]["allOf"][1]["properties"]
        expected[properties["event_class"]["const"]] = frozenset(properties["event_type"]["enum"])
    assert EVENT_TYPES == expected
    for path in (contracts / "examples").glob("*.json"):
        validate_batch(body(json.loads(path.read_text())), "example")
