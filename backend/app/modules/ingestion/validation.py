"""Strict v1 JSON validation and canonicalization, independent of persistence."""

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.modules.ingestion.errors import IngestionError, ValidationIssue
from app.modules.ingestion.values import EventClass

EVENT_TYPES = {
    "authentication": frozenset(
        {
            "authentication.login.succeeded",
            "authentication.login.failed",
            "authentication.mfa.failed",
        }
    ),
    "process": frozenset({"process.started", "process.terminated"}),
    "network": frozenset(
        {
            "network.connection.allowed",
            "network.connection.denied",
            "network.dns.query",
        }
    ),
}
ENVELOPE_FIELDS = frozenset(
    {
        "schema_version",
        "external_event_id",
        "event_class",
        "event_type",
        "occurred_at",
        "payload",
    }
)
RFC3339 = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt][0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?P<fraction>\.[0-9]+)?(?:[Zz]|[+-][0-9]{2}:[0-9]{2})\Z"
)


@dataclass(frozen=True)
class IngestionLimits:
    max_events: int = 100
    max_event_bytes: int = 256 * 1024
    max_payload_bytes: int = 256 * 1024
    max_body_bytes: int = 1024 * 1024

    def __post_init__(self) -> None:
        for value in (
            self.max_events,
            self.max_event_bytes,
            self.max_payload_bytes,
            self.max_body_bytes,
        ):
            if type(value) is not int or value <= 0:
                raise ValueError("Ingestion limits must be positive integers")


DEFAULT_LIMITS = IngestionLimits()


@dataclass(frozen=True)
class ValidatedEvent:
    index: int
    external_event_id: str
    event_class: EventClass
    event_type: str
    occurred_at: datetime
    canonical: bytes
    payload_hash: bytes

    def envelope(self) -> dict[str, Any]:
        return json.loads(self.canonical)


@dataclass(frozen=True)
class ValidatedBatch:
    idempotency_key: str
    events: tuple[ValidatedEvent, ...]
    request_hash: bytes


def canonical_json(value: Any) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def _issue(path: str, code: str, message: str, index: int | None = None) -> None:
    raise IngestionError(
        "EVENT_BATCH_INVALID", (ValidationIssue(index, path, code, message),)
    ) from None


def _reject_constant(_: str) -> None:
    raise ValueError("Non-finite JSON number")


def _timestamp(value: Any, index: int) -> tuple[datetime, str]:
    if not isinstance(value, str):
        _issue("occurred_at", "TIMESTAMP_INVALID", "Expected an RFC3339 string.", index)
    match = RFC3339.fullmatch(value)
    if match is None:
        _issue(
            "occurred_at", "TIMEZONE_REQUIRED", "Expected RFC3339 with an explicit offset.", index
        )
    try:
        if value[-1] not in "Zz" and (int(value[-5:-3]) > 23 or int(value[-2:]) > 59):
            raise ValueError("Invalid numeric offset")
        instant = datetime.fromisoformat(value.upper()).astimezone(UTC)
    except (ValueError, OverflowError):
        _issue("occurred_at", "TIMESTAMP_INVALID", "Invalid timestamp.", index)
    # Keep sub-microsecond digits in the canonical envelope/hash. PostgreSQL's
    # occurred_at column has microsecond precision; raw evidence must not lose digits.
    fraction = (match.group("fraction") or "").rstrip("0").rstrip(".")
    return instant, instant.replace(microsecond=0).isoformat().removesuffix(
        "+00:00"
    ) + fraction + "Z"


def validate_batch(
    body: bytes, idempotency_key: str, limits: IngestionLimits = DEFAULT_LIMITS
) -> ValidatedBatch:
    """Validate the complete wire body before any session or database access."""
    if not isinstance(body, bytes):
        raise TypeError("body must be UTF-8 JSON bytes")
    if len(body) > limits.max_body_bytes:
        raise IngestionError("REQUEST_TOO_LARGE")
    if (
        not isinstance(idempotency_key, str)
        or not 1 <= len(idempotency_key) <= 128
        or any(not "!" <= char <= "~" for char in idempotency_key)
    ):
        _issue(
            "Idempotency-Key", "IDEMPOTENCY_KEY_INVALID", "Expected 1–128 visible ASCII characters."
        )
    try:
        request = json.loads(body.decode("utf-8"), parse_constant=_reject_constant)
    except (ValueError, UnicodeError, RecursionError):
        raise IngestionError("MALFORMED_JSON") from None
    if not isinstance(request, dict) or set(request) != {"events"}:
        _issue("events", "BATCH_ENVELOPE_INVALID", "Expected only the events field.")
    events = request["events"]
    if not isinstance(events, list) or not events:
        _issue("events", "BATCH_EVENTS_INVALID", "Expected a non-empty events array.")
    if len(events) > limits.max_events:
        raise IngestionError("REQUEST_TOO_LARGE")
    validated = []
    identities = set()
    for index, event in enumerate(events):
        if not isinstance(event, dict) or set(event) != ENVELOPE_FIELDS:
            # Never echo untrusted extra field names or source data in errors.
            _issue("events", "EVENT_ENVELOPE_INVALID", "Expected the six v1 event fields.", index)
        if event["schema_version"] != "1.0":
            _issue("schema_version", "SCHEMA_UNSUPPORTED", "Unsupported event schema.", index)
        external_id = event["external_event_id"]
        if not isinstance(external_id, str) or not 1 <= len(external_id) <= 255:
            _issue("external_event_id", "EVENT_ID_INVALID", "Expected 1–255 characters.", index)
        if external_id in identities:
            _issue(
                "external_event_id",
                "EVENT_ID_REPEATED",
                "Event IDs must be distinct in a batch.",
                index,
            )
        identities.add(external_id)
        event_class, event_type = event["event_class"], event["event_type"]
        if not isinstance(event_class, str) or event_class not in EVENT_TYPES:
            _issue("event_class", "EVENT_CLASS_UNSUPPORTED", "Unsupported event class.", index)
        if not isinstance(event_type, str) or event_type not in EVENT_TYPES[event_class]:
            _issue(
                "event_type", "EVENT_TYPE_UNSUPPORTED", "Unsupported type for this class.", index
            )
        instant, timestamp = _timestamp(event["occurred_at"], index)
        if not isinstance(event["payload"], dict):
            _issue("payload", "PAYLOAD_INVALID", "Expected a JSON object.", index)
        try:
            payload = canonical_json(event["payload"])
            serialized = canonical_json(event)
        except (ValueError, UnicodeError, RecursionError):
            _issue("payload", "JSON_VALUE_INVALID", "Expected finite UTF-8 JSON values.", index)
        if len(payload) > limits.max_payload_bytes or len(serialized) > limits.max_event_bytes:
            raise IngestionError("REQUEST_TOO_LARGE")
        envelope = {**event, "occurred_at": timestamp}
        canonical = canonical_json(envelope)
        validated.append(
            ValidatedEvent(
                index,
                external_id,
                event_class,
                event_type,
                instant,
                canonical,
                hashlib.sha256(canonical).digest(),
            )
        )
    canonical_request = canonical_json({"events": [event.envelope() for event in validated]})
    return ValidatedBatch(
        idempotency_key, tuple(validated), hashlib.sha256(canonical_request).digest()
    )
