"""Incident-owned persistence; alert persistence remains owned by detection."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.mixins import CreatedAt, TenantOwned, UpdatedAt, UUIDPrimaryKey


class Incident(UUIDPrimaryKey, TenantOwned, CreatedAt, UpdatedAt, Base):
    __tablename__ = "incidents"
    __table_args__ = (
        UniqueConstraint("organization_id", "id", name="uq_incidents_tenant_id"),
        ForeignKeyConstraint(
            ["organization_id", "assigned_to_user_id"],
            ["memberships.organization_id", "memberships.user_id"],
            name="fk_incidents_tenant_assignee",
        ),
        CheckConstraint("length(trim(title)) > 0", name="title_nonempty"),
        CheckConstraint(
            "severity IN ('info', 'low', 'medium', 'high', 'critical')", name="severity"
        ),
        CheckConstraint("status IN ('open', 'investigating', 'resolved', 'closed')", name="status"),
        CheckConstraint("version > 0", name="version_positive"),
        CheckConstraint(
            "(status IN ('resolved', 'closed')) = (resolved_at IS NOT NULL)",
            name="resolution_state",
        ),
        Index("ix_incidents_tenant_created", "organization_id", "created_at", "id"),
    )

    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20))
    assigned_to_user_id: Mapped[UUID | None]
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, server_default=text("1"))


class IncidentAlert(Base):
    __tablename__ = "incident_alerts"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "incident_id"],
            ["incidents.organization_id", "incidents.id"],
            name="fk_incident_alerts_tenant_incident",
        ),
        ForeignKeyConstraint(
            ["organization_id", "linked_by_user_id"],
            ["memberships.organization_id", "memberships.user_id"],
            name="fk_incident_alerts_tenant_actor",
        ),
    )
    organization_id: Mapped[UUID] = mapped_column(primary_key=True)
    incident_id: Mapped[UUID] = mapped_column(primary_key=True)
    # Deliberately no fake alerts table/FK. AlertReader enforces reference integrity
    # until Fuad supplies persistence and its coordinated composite-FK migration.
    alert_id: Mapped[UUID] = mapped_column(primary_key=True)
    linked_by_user_id: Mapped[UUID | None]
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class IncidentActivity(UUIDPrimaryKey, CreatedAt, Base):
    __tablename__ = "incident_activities"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "incident_id"],
            ["incidents.organization_id", "incidents.id"],
            name="fk_incident_activities_tenant_incident",
        ),
        ForeignKeyConstraint(
            ["organization_id", "actor_user_id"],
            ["memberships.organization_id", "memberships.user_id"],
            name="fk_incident_activities_tenant_actor",
        ),
        UniqueConstraint(
            "organization_id", "incident_id", "version", name="uq_incident_activity_version"
        ),
        CheckConstraint("jsonb_typeof(details) = 'object'", name="details_object"),
        CheckConstraint("version > 0", name="version_positive"),
        CheckConstraint(
            "action IN ('created', 'assigned', 'acknowledged', "
            "'status_changed', 'note_added', 'alert_linked')",
            name="action",
        ),
    )
    organization_id: Mapped[UUID]
    incident_id: Mapped[UUID]
    actor_user_id: Mapped[UUID | None]
    version: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(64))
    details: Mapped[dict[str, Any]] = mapped_column(
        JSONB(none_as_null=True), server_default=text("'{}'::jsonb")
    )
