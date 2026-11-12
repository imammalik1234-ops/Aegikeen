"""Public response shapes only; input validation stays in the ingestion module."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.modules.ingestion.validation import EVENT_TYPES

EVENT_REQUEST_SCHEMA = {
    "oneOf": [
        {
            "type": "object",
            "required": [
                "schema_version",
                "external_event_id",
                "event_class",
                "event_type",
                "occurred_at",
                "payload",
            ],
            "additionalProperties": False,
            "properties": {
                "schema_version": {"type": "string", "const": "1.0"},
                "external_event_id": {"type": "string", "minLength": 1, "maxLength": 255},
                "event_class": {"type": "string", "const": event_class},
                "event_type": {"type": "string", "enum": sorted(event_types)},
                "occurred_at": {
                    "type": "string",
                    "format": "date-time",
                    "pattern": r"([Zz]|[+-][0-9]{2}:[0-9]{2})$",
                },
                "payload": {"type": "object"},
            },
        }
        for event_class, event_types in EVENT_TYPES.items()
    ]
}


class ResponseModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


Count = Annotated[int, Field(ge=0, le=100)]


class EventOutcome(ResponseModel):
    index: Annotated[int, Field(ge=0, le=99)]
    external_event_id: Annotated[str, Field(min_length=1, max_length=255)]
    outcome: Literal["accepted", "duplicate"]
    event_id: UUID


class BatchResponse(ResponseModel):
    batch_id: UUID
    status: Literal["accepted", "duplicate"]
    received_count: Count
    accepted_count: Count
    duplicate_count: Count
    events: list[EventOutcome]


class ValidationDetail(ResponseModel):
    index: Annotated[int, Field(ge=0)] | None = None
    path: str
    code: str
    message: str


class ProblemResponse(ResponseModel):
    type: str
    title: Annotated[str, Field(min_length=1)]
    status: Annotated[int, Field(ge=400, le=599)]
    code: Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9_]+$")]
    detail: str
    request_id: UUID
    errors: list[ValidationDetail] | None = None
