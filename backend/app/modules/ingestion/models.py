"""Durable ingestion records and PostgreSQL work references."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.mixins import CreatedAt, TenantOwned, UUIDPrimaryKey
from app.modules.ingestion.values import BatchStatus, EventClass, OutboxStatus


class IngestionBatch(UUIDPrimaryKey, TenantOwned, Base):
    __tablename__ = "ingestion_batches"
    __table_args__ = (
        UniqueConstraint("organization_id", "id", name="uq_ingestion_batches_tenant_id"),
        # Also bind an event's source to the source of its batch.
        UniqueConstraint(
            "organization_id", "source_id", "id", name="uq_ingestion_batches_source_id"
        ),
        UniqueConstraint(
            "organization_id",
            "source_id",
            "idempotency_key",
            name="uq_ingestion_batches_idempotency",
        ),
        ForeignKeyConstraint(
            ["organization_id", "source_id"],
            ["security_sources.organization_id", "security_sources.id"],
            name="fk_ingestion_batches_tenant_source",
        ),
        CheckConstraint(
            "status IN ('accepted', 'duplicate', 'processing', 'processed', 'failed')",
            name="status",
        ),
        CheckConstraint(
            "received_count >= 0 AND accepted_count >= 0 AND duplicate_count >= 0",
            name="counts_nonnegative",
        ),
        CheckConstraint("received_count = accepted_count + duplicate_count", name="counts_total"),
        Index("ix_ingestion_batches_tenant_received", "organization_id", text("received_at DESC")),
    )

    source_id: Mapped[UUID]
    idempotency_key: Mapped[str] = mapped_column(String(128))
    request_hash: Mapped[bytes] = mapped_column(LargeBinary)
    status: Mapped[BatchStatus] = mapped_column(String(20))
    received_count: Mapped[int] = mapped_column(Integer)
    accepted_count: Mapped[int] = mapped_column(Integer)
    duplicate_count: Mapped[int] = mapped_column(Integer)
    response_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB(none_as_null=True))
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SecurityEvent(UUIDPrimaryKey, TenantOwned, Base):
    __tablename__ = "security_events"
    __table_args__ = (
        UniqueConstraint("organization_id", "id", name="uq_security_events_tenant_id"),
        UniqueConstraint(
            "organization_id", "source_id", "external_event_id", name="uq_security_events_identity"
        ),
        ForeignKeyConstraint(
            ["organization_id", "source_id"],
            ["security_sources.organization_id", "security_sources.id"],
            name="fk_security_events_tenant_source",
        ),
        ForeignKeyConstraint(
            ["organization_id", "ingestion_batch_id"],
            ["ingestion_batches.organization_id", "ingestion_batches.id"],
            name="fk_security_events_tenant_batch",
        ),
        ForeignKeyConstraint(
            ["organization_id", "source_id", "ingestion_batch_id"],
            [
                "ingestion_batches.organization_id",
                "ingestion_batches.source_id",
                "ingestion_batches.id",
            ],
            name="fk_security_events_batch_source",
        ),
        CheckConstraint(
            "event_class IN ('authentication', 'process', 'network')", name="event_class"
        ),
        CheckConstraint("jsonb_typeof(raw_payload) = 'object'", name="raw_payload_object"),
        Index(
            "ix_security_events_tenant_timeline", "organization_id", text("occurred_at DESC"), "id"
        ),
        Index(
            "ix_security_events_source_timeline",
            "organization_id",
            "source_id",
            text("occurred_at DESC"),
        ),
        Index("ix_security_events_tenant_batch", "organization_id", "ingestion_batch_id"),
    )

    source_id: Mapped[UUID]
    ingestion_batch_id: Mapped[UUID]
    external_event_id: Mapped[str] = mapped_column(String(255))
    event_class: Mapped[EventClass] = mapped_column(String(32))
    event_type: Mapped[str] = mapped_column(String(100))
    schema_version: Mapped[str] = mapped_column(String(16))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    raw_payload: Mapped[dict[str, Any]] = mapped_column(JSONB(none_as_null=True))
    normalized_payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    payload_hash: Mapped[bytes] = mapped_column(LargeBinary)
    normalized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OutboxJob(UUIDPrimaryKey, TenantOwned, CreatedAt, Base):
    __tablename__ = "outbox_jobs"
    __table_args__ = (
        UniqueConstraint("organization_id", "id", name="uq_outbox_jobs_tenant_id"),
        UniqueConstraint("organization_id", "job_type", "dedupe_key", name="uq_outbox_jobs_dedupe"),
        ForeignKeyConstraint(
            ["organization_id", "ingestion_batch_id"],
            ["ingestion_batches.organization_id", "ingestion_batches.id"],
            name="fk_outbox_jobs_tenant_batch",
        ),
        CheckConstraint(
            "status IN ('pending', 'processing', 'completed', 'dead_letter')", name="status"
        ),
        CheckConstraint("attempts >= 0", name="attempts_nonnegative"),
        CheckConstraint("max_attempts > 0", name="max_attempts_positive"),
        CheckConstraint(
            "status <> 'processing' OR lease_expires_at IS NOT NULL", name="processing_lease"
        ),
        CheckConstraint(
            "status <> 'processing' OR (locked_by IS NOT NULL AND locked_by ~ '[^[:space:]]')",
            name="processing_worker",
        ),
        CheckConstraint(
            "status <> 'completed' OR completed_at IS NOT NULL", name="completed_timestamp"
        ),
        CheckConstraint("status <> 'pending' OR attempts <= max_attempts", name="pending_attempts"),
        Index(
            "ix_outbox_jobs_pending",
            "available_at",
            "created_at",
            postgresql_where=text("status = 'pending'"),
        ),
        Index("ix_outbox_jobs_status_lease", "status", "lease_expires_at"),
    )

    ingestion_batch_id: Mapped[UUID]
    job_type: Mapped[str] = mapped_column(String(64))
    dedupe_key: Mapped[str] = mapped_column(String(160))
    status: Mapped[OutboxStatus] = mapped_column(String(20))
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    max_attempts: Mapped[int] = mapped_column(Integer)
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    locked_by: Mapped[str | None] = mapped_column(String(100))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(String(100))
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
