"""Tenant-scoped incident workflow; detection-owned alert FK awaits integration.

Revision ID: 0004_incidents
Revises: 0003_core_checks
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0004_incidents"
down_revision = "0003_core_checks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "incidents",
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("severity", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("assigned_to_user_id", sa.Uuid(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(status IN ('resolved', 'closed')) = (resolved_at IS NOT NULL)",
            name=op.f("ck_incidents_resolution_state"),
        ),
        sa.CheckConstraint(
            "severity IN ('info', 'low', 'medium', 'high', 'critical')",
            name=op.f("ck_incidents_severity"),
        ),
        sa.CheckConstraint(
            "status IN ('open', 'investigating', 'resolved', 'closed')",
            name=op.f("ck_incidents_status"),
        ),
        sa.CheckConstraint("length(trim(title)) > 0", name=op.f("ck_incidents_title_nonempty")),
        sa.CheckConstraint("version > 0", name=op.f("ck_incidents_version_positive")),
        sa.ForeignKeyConstraint(
            ["organization_id", "assigned_to_user_id"],
            ["memberships.organization_id", "memberships.user_id"],
            name="fk_incidents_tenant_assignee",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_incidents_organization_id_organizations"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_incidents")),
        sa.UniqueConstraint("organization_id", "id", name="uq_incidents_tenant_id"),
    )
    op.create_index(
        "ix_incidents_tenant_created",
        "incidents",
        ["organization_id", "created_at", "id"],
        unique=False,
    )
    op.create_table(
        "incident_alerts",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("incident_id", sa.Uuid(), nullable=False),
        sa.Column("alert_id", sa.Uuid(), nullable=False),
        sa.Column("linked_by_user_id", sa.Uuid(), nullable=True),
        sa.Column(
            "linked_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "incident_id"],
            ["incidents.organization_id", "incidents.id"],
            name="fk_incident_alerts_tenant_incident",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "linked_by_user_id"],
            ["memberships.organization_id", "memberships.user_id"],
            name="fk_incident_alerts_tenant_actor",
        ),
        sa.PrimaryKeyConstraint(
            "organization_id", "incident_id", "alert_id", name=op.f("pk_incident_alerts")
        ),
    )
    op.create_table(
        "incident_activities",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("incident_id", sa.Uuid(), nullable=False),
        sa.Column("actor_user_id", sa.Uuid(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column(
            "details",
            postgresql.JSONB(none_as_null=True, astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "action IN ('created', 'assigned', 'acknowledged', "
            "'status_changed', 'note_added', 'alert_linked')",
            name=op.f("ck_incident_activities_action"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(details) = 'object'", name=op.f("ck_incident_activities_details_object")
        ),
        sa.CheckConstraint("version > 0", name=op.f("ck_incident_activities_version_positive")),
        sa.ForeignKeyConstraint(
            ["organization_id", "actor_user_id"],
            ["memberships.organization_id", "memberships.user_id"],
            name="fk_incident_activities_tenant_actor",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "incident_id"],
            ["incidents.organization_id", "incidents.id"],
            name="fk_incident_activities_tenant_incident",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_incident_activities")),
        sa.UniqueConstraint(
            "organization_id", "incident_id", "version", name="uq_incident_activity_version"
        ),
    )


def downgrade() -> None:
    op.drop_table("incident_activities")
    op.drop_table("incident_alerts")
    op.drop_index("ix_incidents_tenant_created", table_name="incidents")
    op.drop_table("incidents")
