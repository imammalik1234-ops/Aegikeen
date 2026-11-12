"""PostgreSQL outbox claiming, fenced execution, retries and recovery."""

import json
import logging
import random
import socket
import time
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import case, func, or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.modules.ingestion.models import IngestionBatch, OutboxJob, SecurityEvent
from app.workers.handlers import (
    EVENT_BATCH_PROCESS,
    BatchWork,
    EventRecord,
    HandlerRegistry,
    PermanentJobFailure,
    ProcessingResult,
    TransientJobFailure,
)

logger = logging.getLogger("sentinel.worker")
MAX_BATCH_EVENTS = 100


@dataclass(frozen=True)
class Claim:
    job_id: UUID
    organization_id: UUID
    batch_id: UUID
    job_type: str
    attempt: int
    lease_expires_at: datetime


@dataclass(frozen=True)
class WorkerOutcome:
    job_id: UUID
    job_type: str
    outcome: str
    attempt: int
    duration_ms: int


class LeaseLost(Exception):
    """The current process no longer owns an active lease."""


class ScopedBatchEffects:
    """Restrict handler writes to events in this verified organization and batch."""

    def __init__(self, session: Session, work: BatchWork) -> None:
        self._session = session
        self._work = work
        self._event_ids = {event.id for event in work.events}
        self.normalized_ids: set[UUID] = set()

    def set_normalized(self, event_id: UUID, payload: dict[str, object]) -> None:
        if event_id not in self._event_ids or event_id in self.normalized_ids:
            raise PermanentJobFailure("EVENT_REFERENCE_INVALID")
        if not isinstance(payload, dict):
            raise PermanentJobFailure("NORMALIZATION_INVALID")
        try:
            json.dumps(payload, allow_nan=False)
        except (TypeError, ValueError):
            raise PermanentJobFailure("NORMALIZATION_INVALID") from None
        changed = self._session.execute(
            update(SecurityEvent)
            .where(
                SecurityEvent.id == event_id,
                SecurityEvent.organization_id == self._work.organization_id,
                SecurityEvent.source_id == self._work.source_id,
                SecurityEvent.ingestion_batch_id == self._work.batch_id,
            )
            .values(normalized_payload=deepcopy(payload), normalized_at=func.clock_timestamp())
        )
        if changed.rowcount != 1:
            raise PermanentJobFailure("EVENT_REFERENCE_INVALID")
        self.normalized_ids.add(event_id)


class OutboxWorker:
    def __init__(
        self,
        sessions: sessionmaker[Session],
        handlers: HandlerRegistry,
        *,
        lease_seconds: int,
        retry_base_seconds: int,
        retry_cap_seconds: int,
        worker_id: str | None = None,
        jitter: Callable[[float, float], float] = random.uniform,
    ) -> None:
        if (
            any(
                type(value) is not int or value <= 0
                for value in (lease_seconds, retry_base_seconds, retry_cap_seconds)
            )
            or retry_cap_seconds < retry_base_seconds
        ):
            raise ValueError("Worker lease and retry intervals must be positive and bounded")
        identity = worker_id or f"{socket.gethostname()[:32]}:{uuid4().hex}"
        if len(identity) > 100 or not identity.strip():
            raise ValueError("Worker identity must fit the database column")
        self.sessions = sessions
        self.handlers = dict(handlers)
        self.lease = timedelta(seconds=lease_seconds)
        self.retry_base_seconds = retry_base_seconds
        self.retry_cap_seconds = retry_cap_seconds
        self.worker_id = identity
        self.jitter = jitter

    def _owned(self, job: OutboxJob, claim: Claim, now: datetime) -> bool:
        return (
            job.status == "processing"
            and job.locked_by == self.worker_id
            and job.attempts == claim.attempt
            and job.lease_expires_at == claim.lease_expires_at
            and job.lease_expires_at > now
        )

    def _fence(self, claim: Claim):
        return (
            OutboxJob.id == claim.job_id,
            OutboxJob.organization_id == claim.organization_id,
            OutboxJob.status == "processing",
            OutboxJob.locked_by == self.worker_id,
            OutboxJob.attempts == claim.attempt,
            OutboxJob.lease_expires_at == claim.lease_expires_at,
            OutboxJob.lease_expires_at > func.clock_timestamp(),
        )

    def claim_one(self) -> Claim | WorkerOutcome | None:
        """Commit ownership before invoking a handler. Expired leases are eligible."""

        with self.sessions() as session, session.begin():
            now = session.scalar(select(func.clock_timestamp()))
            eligible_at = case(
                (OutboxJob.status == "pending", OutboxJob.available_at),
                else_=OutboxJob.lease_expires_at,
            )
            query = select(OutboxJob)
            if EVENT_BATCH_PROCESS not in self.handlers:
                # Keep known work retryable until its processor is deployed;
                # unavailable code must not consume attempts or fail the batch.
                query = query.where(OutboxJob.job_type != EVENT_BATCH_PROCESS)
            job = session.scalars(
                query.where(
                    or_(
                        (OutboxJob.status == "pending") & (OutboxJob.available_at <= now),
                        (OutboxJob.status == "processing") & (OutboxJob.lease_expires_at <= now),
                    )
                )
                .order_by(eligible_at, OutboxJob.created_at, OutboxJob.id)
                .with_for_update(skip_locked=True)
                .limit(1)
            ).first()
            if job is None:
                return None
            if job.attempts >= job.max_attempts:
                job.status = "dead_letter"
                job.locked_by = None
                job.lease_expires_at = None
                job.last_error_code = "ATTEMPTS_EXHAUSTED"
                job.last_error_at = now
                self._set_batch_status(
                    session, job.organization_id, job.ingestion_batch_id, "failed"
                )
                return WorkerOutcome(job.id, job.job_type, "dead_letter", job.attempts, 0)
            job.status = "processing"
            job.attempts += 1
            job.locked_by = self.worker_id
            job.lease_expires_at = now + self.lease
            self._set_batch_status(
                session, job.organization_id, job.ingestion_batch_id, "processing"
            )
            return Claim(
                job.id,
                job.organization_id,
                job.ingestion_batch_id,
                job.job_type,
                job.attempts,
                job.lease_expires_at,
            )

    @staticmethod
    def _set_batch_status(
        session: Session, organization_id: UUID, batch_id: UUID, status: str
    ) -> None:
        values: dict[str, object] = {"status": status}
        if status == "processed":
            values["processed_at"] = func.clock_timestamp()
        result = session.execute(
            update(IngestionBatch)
            .where(IngestionBatch.organization_id == organization_id, IngestionBatch.id == batch_id)
            .values(**values)
        )
        if result.rowcount != 1:
            raise RuntimeError("Referenced ingestion batch is unavailable")

    def _load_work(self, session: Session, claim: Claim) -> BatchWork:
        batch = session.scalar(
            select(IngestionBatch).where(
                IngestionBatch.organization_id == claim.organization_id,
                IngestionBatch.id == claim.batch_id,
            )
        )
        if batch is None:
            raise PermanentJobFailure("BATCH_NOT_FOUND")
        events = tuple(
            session.scalars(
                select(SecurityEvent)
                .where(
                    SecurityEvent.organization_id == claim.organization_id,
                    SecurityEvent.ingestion_batch_id == claim.batch_id,
                    SecurityEvent.source_id == batch.source_id,
                )
                .order_by(SecurityEvent.id)
                .limit(MAX_BATCH_EVENTS + 1)
            )
        )
        if not events or len(events) > MAX_BATCH_EVENTS or len(events) != batch.accepted_count:
            raise PermanentJobFailure("BATCH_EVENTS_INVALID")
        records = tuple(
            EventRecord(
                event.id,
                event.external_event_id,
                event.event_class,
                event.event_type,
                event.schema_version,
                event.occurred_at,
                event.received_at,
                deepcopy(event.raw_payload),
            )
            for event in events
        )
        return BatchWork(
            claim.job_id,
            claim.organization_id,
            claim.batch_id,
            batch.source_id,
            claim.attempt,
            records,
        )

    def _execute(self, claim: Claim) -> str:
        handler = self.handlers.get(claim.job_type)
        if handler is None:
            raise PermanentJobFailure("UNSUPPORTED_JOB_TYPE")
        with self.sessions() as session, session.begin():
            job = session.scalar(
                select(OutboxJob)
                .where(
                    OutboxJob.id == claim.job_id,
                    OutboxJob.organization_id == claim.organization_id,
                )
                .with_for_update()
            )
            now = session.scalar(select(func.clock_timestamp()))
            if job is None or not self._owned(job, claim, now):
                raise LeaseLost
            work = self._load_work(session, claim)
            effects = ScopedBatchEffects(session, work)
            result = handler(work, effects)
            if not isinstance(result, ProcessingResult) or (
                type(result.processed_events) is not int
                or result.processed_events != len(work.events)
                or len(effects.normalized_ids) != len(work.events)
            ):
                raise PermanentJobFailure("HANDLER_RESULT_INVALID")
            transitioned = session.execute(
                update(OutboxJob)
                .where(*self._fence(claim))
                .values(
                    status="completed",
                    completed_at=func.clock_timestamp(),
                    locked_by=None,
                    lease_expires_at=None,
                )
            )
            if transitioned.rowcount != 1:
                raise LeaseLost
            self._set_batch_status(session, claim.organization_id, claim.batch_id, "processed")
        return "completed"

    def _backoff(self, attempt: int) -> timedelta:
        # Equal jitter avoids a zero-delay retry storm and caps the full delay.
        ceiling = min(self.retry_cap_seconds, self.retry_base_seconds * 2 ** min(attempt - 1, 30))
        return timedelta(seconds=self.jitter(ceiling / 2, ceiling))

    def _fail(self, claim: Claim, code: str, *, permanent: bool) -> str:
        with self.sessions() as session, session.begin():
            job = session.scalar(
                select(OutboxJob)
                .where(
                    OutboxJob.id == claim.job_id,
                    OutboxJob.organization_id == claim.organization_id,
                )
                .with_for_update()
            )
            if job is None or not self._owned(
                job, claim, session.scalar(select(func.clock_timestamp()))
            ):
                return "lease_lost"
            terminal = permanent or job.attempts >= job.max_attempts
            status = "dead_letter" if terminal else "pending"
            values: dict[str, object] = {
                "status": status,
                "locked_by": None,
                "lease_expires_at": None,
                "last_error_code": code,
                "last_error_at": func.clock_timestamp(),
            }
            if not terminal:
                values["available_at"] = func.clock_timestamp() + self._backoff(job.attempts)
            transitioned = session.execute(
                update(OutboxJob).where(*self._fence(claim)).values(**values)
            )
            if transitioned.rowcount != 1:
                raise LeaseLost
            if terminal:
                self._set_batch_status(session, claim.organization_id, claim.batch_id, "failed")
        return status

    def run_once(self) -> WorkerOutcome | None:
        claim = self.claim_one()
        if claim is None:
            return None
        if isinstance(claim, WorkerOutcome):
            outcome = claim
        else:
            start = time.perf_counter()
            try:
                status = self._execute(claim)
            except LeaseLost:
                status = "lease_lost"
            except PermanentJobFailure as error:
                status = self._fail(claim, error.code, permanent=True)
            except TransientJobFailure as error:
                status = self._fail(claim, error.code, permanent=False)
            except Exception:
                # Never log exception text: a driver/handler error can contain secrets.
                logger.error(
                    "%s",
                    json.dumps(
                        {
                            "worker_id": self.worker_id,
                            "job_id": str(claim.job_id),
                            "outcome": "handler_unexpected",
                        }
                    ),
                )
                status = self._fail(claim, "HANDLER_UNEXPECTED", permanent=False)
            outcome = WorkerOutcome(
                claim.job_id,
                claim.job_type,
                status,
                claim.attempt,
                int((time.perf_counter() - start) * 1000),
            )
        logger.info(
            "%s",
            json.dumps(
                {
                    "worker_id": self.worker_id,
                    "job_id": str(outcome.job_id),
                    "job_type": outcome.job_type,
                    "outcome": outcome.outcome,
                    "attempt": outcome.attempt,
                    "duration_ms": outcome.duration_ms,
                }
            ),
        )
        return outcome
