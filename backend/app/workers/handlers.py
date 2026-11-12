"""Typed integration boundary for idempotent outbox processors.

Handlers run inside a database transaction that also completes the outbox job.
They must make all database effects idempotent for the same job ID: a lease can
expire after a handler starts, and external effects cannot be rolled back here.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID


@dataclass(frozen=True)
class EventRecord:
    """Detached, tenant-scoped evidence supplied to a processor."""

    id: UUID
    external_event_id: str
    event_class: str
    event_type: str
    schema_version: str
    occurred_at: datetime
    received_at: datetime
    raw_payload: Mapping[str, Any]


@dataclass(frozen=True)
class BatchWork:
    job_id: UUID
    organization_id: UUID
    batch_id: UUID
    source_id: UUID
    attempt: int
    events: tuple[EventRecord, ...]


class BatchEffects(Protocol):
    """Only tenant-scoped writes approved for the current processor boundary."""

    def set_normalized(self, event_id: UUID, payload: dict[str, Any]) -> None: ...


@dataclass(frozen=True)
class ProcessingResult:
    """A handler's durable database work completed without an error."""

    processed_events: int


class JobFailure(Exception):
    """An operator-safe code only; never accept exception or payload text."""

    def __init__(self, code: str) -> None:
        if (
            not code
            or len(code) > 100
            or not code.isascii()
            or not all(
                character.isupper() or character.isdigit() or character == "_" for character in code
            )
        ):
            raise ValueError("Job error code must be an uppercase ASCII identifier")
        self.code = code
        super().__init__(code)


class TransientJobFailure(JobFailure):
    """Retry the same job after bounded backoff."""


class PermanentJobFailure(JobFailure):
    """Quarantine the job without retrying the handler."""


type JobHandler = Callable[[BatchWork, BatchEffects], ProcessingResult]
type HandlerRegistry = dict[str, JobHandler]
EVENT_BATCH_PROCESS = "event_batch.process"


def production_handlers() -> HandlerRegistry:
    """Fuad's detection processor will register here when available."""

    return {}
