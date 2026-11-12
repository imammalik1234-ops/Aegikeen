"""Atomic batch acceptance using PostgreSQL uniqueness as the concurrency arbiter."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.db.models import IngestionBatch, Organization, OutboxJob, SecurityEvent, SecuritySource
from app.modules.ingestion.errors import IngestionError
from app.modules.ingestion.validation import (
    DEFAULT_LIMITS,
    IngestionLimits,
    ValidatedBatch,
    validate_batch,
)


@dataclass(frozen=True)
class VerifiedSourceContext:
    """Only the trusted source-authentication boundary may construct this context."""

    organization_id: UUID
    source_id: UUID

    def __post_init__(self) -> None:
        if not isinstance(self.organization_id, UUID) or not isinstance(self.source_id, UUID):
            raise TypeError("Verified context requires UUID identities")


@dataclass(frozen=True)
class IngestionResult:
    response: dict[str, Any]
    replayed: bool


class IngestionService:
    def __init__(
        self,
        session_factory: Callable[[], Session],
        *,
        max_attempts: int,
        limits: IngestionLimits = DEFAULT_LIMITS,
    ) -> None:
        if type(max_attempts) is not int or max_attempts <= 0:
            raise ValueError("max_attempts must be a positive configured integer")
        self._sessions = session_factory
        self._max_attempts = max_attempts
        self._limits = limits

    def ingest(
        self, context: VerifiedSourceContext, idempotency_key: str, body: bytes
    ) -> IngestionResult:
        batch = validate_batch(body, idempotency_key, self._limits)
        # Own a fresh session and top-level transaction, never the caller's unrelated work.
        # Commit (including commit-time failures) finishes before a result escapes.
        try:
            with self._sessions() as session, session.begin():
                result = self._persist(session, context, batch)
            return result
        except SQLAlchemyError:
            # Database errors can contain SQL parameters/raw telemetry: expose only a safe code.
            # An uncertain commit outcome is retried by the caller with the same key.
            raise IngestionError("INGESTION_UNAVAILABLE") from None

    def _persist(
        self, session: Session, context: VerifiedSourceContext, batch: ValidatedBatch
    ) -> IngestionResult:
        scope = {"organization_id": context.organization_id, "source_id": context.source_id}
        organization = session.scalar(
            select(Organization.id)
            .where(Organization.id == context.organization_id, Organization.status == "active")
            .with_for_update(read=True)
        )
        if organization is None:
            raise IngestionError("SOURCE_INGESTION_FORBIDDEN")
        source = session.scalar(
            select(SecuritySource.id)
            .where(
                SecuritySource.organization_id == context.organization_id,
                SecuritySource.id == context.source_id,
                SecuritySource.status == "active",
            )
            .with_for_update(read=True)
        )
        if source is None:
            raise IngestionError("SOURCE_INGESTION_FORBIDDEN")

        count = len(batch.events)
        batch_id = session.scalar(
            insert(IngestionBatch)
            .values(
                **scope,
                idempotency_key=batch.idempotency_key,
                request_hash=batch.request_hash,
                status="accepted",
                received_count=count,
                accepted_count=0,
                duplicate_count=count,
                response_snapshot={},
            )
            .on_conflict_do_nothing(constraint="uq_ingestion_batches_idempotency")
            .returning(IngestionBatch.id)
        )
        if batch_id is None:
            # ON CONFLICT waits for a concurrent owner. A new READ COMMITTED statement
            # sees that transaction's complete response, never its provisional batch row.
            existing = session.execute(
                select(IngestionBatch.request_hash, IngestionBatch.response_snapshot).where(
                    IngestionBatch.organization_id == context.organization_id,
                    IngestionBatch.source_id == context.source_id,
                    IngestionBatch.idempotency_key == batch.idempotency_key,
                )
            ).one()
            if existing.request_hash != batch.request_hash:
                raise IngestionError("IDEMPOTENCY_KEY_REUSED")
            return IngestionResult(existing.response_snapshot, replayed=True)

        outcomes = {}
        accepted = 0
        # Consistent lock acquisition prevents overlapping batches in reversed request
        # order from deadlocking over event identity. Responses retain original order.
        for event in sorted(batch.events, key=lambda item: item.external_event_id):
            event_id = session.scalar(
                insert(SecurityEvent)
                .values(
                    **scope,
                    ingestion_batch_id=batch_id,
                    external_event_id=event.external_event_id,
                    event_class=event.event_class,
                    event_type=event.event_type,
                    schema_version="1.0",
                    occurred_at=event.occurred_at,
                    raw_payload=event.envelope(),
                    payload_hash=event.payload_hash,
                )
                .on_conflict_do_nothing(constraint="uq_security_events_identity")
                .returning(SecurityEvent.id)
            )
            outcome = "accepted"
            if event_id is None:
                existing = session.execute(
                    select(SecurityEvent.id, SecurityEvent.payload_hash)
                    .where(
                        SecurityEvent.organization_id == context.organization_id,
                        SecurityEvent.source_id == context.source_id,
                        SecurityEvent.external_event_id == event.external_event_id,
                    )
                    .with_for_update(read=True)
                ).one()
                if existing.payload_hash != event.payload_hash:
                    raise IngestionError("EVENT_ID_CONFLICT")
                event_id, outcome = existing.id, "duplicate"
            else:
                accepted += 1
            outcomes[event.index] = {
                "index": event.index,
                "external_event_id": event.external_event_id,
                "outcome": outcome,
                "event_id": str(event_id),
            }
        response = {
            "batch_id": str(batch_id),
            "status": "accepted" if accepted else "duplicate",
            "received_count": count,
            "accepted_count": accepted,
            "duplicate_count": count - accepted,
            "events": [outcomes[index] for index in range(count)],
        }
        session.execute(
            update(IngestionBatch)
            .where(
                IngestionBatch.organization_id == context.organization_id,
                IngestionBatch.id == batch_id,
            )
            .values(
                status=response["status"],
                accepted_count=accepted,
                duplicate_count=count - accepted,
                response_snapshot=response,
            )
        )
        if accepted:
            session.execute(
                insert(OutboxJob).values(
                    organization_id=context.organization_id,
                    ingestion_batch_id=batch_id,
                    job_type="event_batch.process",
                    dedupe_key=str(batch_id),
                    status="pending",
                    max_attempts=self._max_attempts,
                )
            )
        # Detach response JSON from ORM/driver mutable state as well as subsequent callers.
        return IngestionResult(json.loads(json.dumps(response)), replayed=False)
