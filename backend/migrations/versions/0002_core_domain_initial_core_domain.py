"""initial core domain

Revision ID: 0002_core_domain
Revises: 0001_baseline
Create Date: 2026-11-12 14:11:47.924620
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_core_domain"
down_revision: str | Sequence[str] | None = "0001_baseline"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Parents precede children; all tenant relationships retain organization_id.
    op.create_table(
        "organizations",
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("slug", sa.String(length=80), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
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
            "slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'", name=op.f("ck_organizations_slug_format")
        ),
        sa.CheckConstraint(
            "status IN ('active', 'suspended')", name=op.f("ck_organizations_status")
        ),
        sa.CheckConstraint("length(trim(name)) > 0", name=op.f("ck_organizations_name_nonempty")),
        sa.CheckConstraint("length(trim(slug)) > 0", name=op.f("ck_organizations_slug_nonempty")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_organizations")),
        sa.UniqueConstraint("slug", name="uq_organizations_slug"),
    )
    op.create_table(
        "users",
        sa.Column("oidc_issuer", sa.Text(), nullable=False),
        sa.Column("oidc_subject", sa.Text(), nullable=False),
        sa.Column("email", sa.Text(), nullable=True),
        sa.Column("display_name", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("status IN ('active', 'disabled')", name=op.f("ck_users_status")),
        sa.CheckConstraint("length(trim(oidc_issuer)) > 0", name=op.f("ck_users_issuer_nonempty")),
        sa.CheckConstraint(
            "length(trim(oidc_subject)) > 0", name=op.f("ck_users_subject_nonempty")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("oidc_issuer", "oidc_subject", name="uq_users_oidc_identity"),
    )
    op.create_table(
        "memberships",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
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
            "role IN ('owner', 'admin', 'analyst', 'viewer')", name=op.f("ck_memberships_role")
        ),
        sa.CheckConstraint(
            "status IN ('invited', 'active', 'suspended')", name=op.f("ck_memberships_status")
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_memberships_organization_id_organizations"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_memberships_user_id_users")
        ),
        sa.PrimaryKeyConstraint("organization_id", "user_id", name=op.f("pk_memberships")),
    )
    op.create_index(
        "ix_memberships_user_status", "memberships", ["user_id", "status"], unique=False
    )
    op.create_table(
        "security_sources",
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("source_type", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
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
            "status IN ('active', 'disabled')", name=op.f("ck_security_sources_status")
        ),
        sa.CheckConstraint(
            "length(trim(name)) > 0", name=op.f("ck_security_sources_name_nonempty")
        ),
        sa.CheckConstraint(
            "length(trim(source_type)) > 0", name=op.f("ck_security_sources_source_type_nonempty")
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "created_by_user_id"],
            ["memberships.organization_id", "memberships.user_id"],
            name="fk_security_sources_creator_membership",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_security_sources_organization_id_organizations"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_security_sources")),
        sa.UniqueConstraint("organization_id", "id", name="uq_security_sources_tenant_id"),
        sa.UniqueConstraint("organization_id", "name", name="uq_security_sources_tenant_name"),
    )
    op.create_index(
        "ix_security_sources_tenant_status",
        "security_sources",
        ["organization_id", "status"],
        unique=False,
    )
    op.create_table(
        "ingestion_batches",
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("request_hash", sa.LargeBinary(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("received_count", sa.Integer(), nullable=False),
        sa.Column("accepted_count", sa.Integer(), nullable=False),
        sa.Column("duplicate_count", sa.Integer(), nullable=False),
        sa.Column(
            "response_snapshot",
            postgresql.JSONB(none_as_null=True, astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "status IN ('accepted', 'duplicate', 'processing', 'processed', 'failed')",
            name=op.f("ck_ingestion_batches_status"),
        ),
        sa.CheckConstraint(
            "received_count = accepted_count + duplicate_count",
            name=op.f("ck_ingestion_batches_counts_total"),
        ),
        sa.CheckConstraint(
            "received_count >= 0 AND accepted_count >= 0 AND duplicate_count >= 0",
            name=op.f("ck_ingestion_batches_counts_nonnegative"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "source_id"],
            ["security_sources.organization_id", "security_sources.id"],
            name="fk_ingestion_batches_tenant_source",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_ingestion_batches_organization_id_organizations"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ingestion_batches")),
        sa.UniqueConstraint("organization_id", "id", name="uq_ingestion_batches_tenant_id"),
        sa.UniqueConstraint(
            "organization_id", "source_id", "id", name="uq_ingestion_batches_source_id"
        ),
        sa.UniqueConstraint(
            "organization_id",
            "source_id",
            "idempotency_key",
            name="uq_ingestion_batches_idempotency",
        ),
    )
    op.create_index(
        "ix_ingestion_batches_tenant_received",
        "ingestion_batches",
        ["organization_id", sa.literal_column("received_at DESC")],
        unique=False,
    )
    op.create_table(
        "source_credentials",
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("credential_prefix", sa.String(length=24), nullable=False),
        sa.Column("credential_hash", sa.LargeBinary(), nullable=False),
        sa.Column("scopes", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "cardinality(scopes) > 0", name=op.f("ck_source_credentials_scopes_nonempty")
        ),
        sa.CheckConstraint(
            "expires_at IS NULL OR expires_at > created_at",
            name=op.f("ck_source_credentials_expiry"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "source_id"],
            ["security_sources.organization_id", "security_sources.id"],
            name="fk_source_credentials_tenant_source",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_source_credentials_organization_id_organizations"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_source_credentials")),
        sa.UniqueConstraint("credential_hash", name="uq_source_credentials_hash"),
    )
    op.create_index(
        "ix_source_credentials_prefix", "source_credentials", ["credential_prefix"], unique=False
    )
    op.create_table(
        "outbox_jobs",
        sa.Column("ingestion_batch_id", sa.Uuid(), nullable=False),
        sa.Column("job_type", sa.String(length=64), nullable=False),
        sa.Column("dedupe_key", sa.String(length=160), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column(
            "available_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("locked_by", sa.String(length=100), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_code", sa.String(length=100), nullable=True),
        sa.Column("last_error_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status <> 'processing' OR lease_expires_at IS NOT NULL",
            name=op.f("ck_outbox_jobs_processing_lease"),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'processing', 'completed', 'dead_letter')",
            name=op.f("ck_outbox_jobs_status"),
        ),
        sa.CheckConstraint("attempts >= 0", name=op.f("ck_outbox_jobs_attempts_nonnegative")),
        sa.CheckConstraint("max_attempts > 0", name=op.f("ck_outbox_jobs_max_attempts_positive")),
        sa.ForeignKeyConstraint(
            ["organization_id", "ingestion_batch_id"],
            ["ingestion_batches.organization_id", "ingestion_batches.id"],
            name="fk_outbox_jobs_tenant_batch",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_outbox_jobs_organization_id_organizations"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_outbox_jobs")),
        sa.UniqueConstraint("organization_id", "id", name="uq_outbox_jobs_tenant_id"),
        sa.UniqueConstraint(
            "organization_id", "job_type", "dedupe_key", name="uq_outbox_jobs_dedupe"
        ),
    )
    op.create_index(
        "ix_outbox_jobs_pending",
        "outbox_jobs",
        ["available_at", "created_at"],
        unique=False,
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_index(
        "ix_outbox_jobs_status_lease", "outbox_jobs", ["status", "lease_expires_at"], unique=False
    )
    op.create_table(
        "security_events",
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("ingestion_batch_id", sa.Uuid(), nullable=False),
        sa.Column("external_event_id", sa.String(length=255), nullable=False),
        sa.Column("event_class", sa.String(length=32), nullable=False),
        sa.Column("event_type", sa.String(length=100), nullable=False),
        sa.Column("schema_version", sa.String(length=16), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "raw_payload",
            postgresql.JSONB(none_as_null=True, astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "normalized_payload",
            postgresql.JSONB(none_as_null=True, astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("payload_hash", sa.LargeBinary(), nullable=False),
        sa.Column("normalized_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "event_class IN ('authentication', 'process', 'network')",
            name=op.f("ck_security_events_event_class"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(raw_payload) = 'object'",
            name=op.f("ck_security_events_raw_payload_object"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "ingestion_batch_id"],
            ["ingestion_batches.organization_id", "ingestion_batches.id"],
            name="fk_security_events_tenant_batch",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "source_id", "ingestion_batch_id"],
            [
                "ingestion_batches.organization_id",
                "ingestion_batches.source_id",
                "ingestion_batches.id",
            ],
            name="fk_security_events_batch_source",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "source_id"],
            ["security_sources.organization_id", "security_sources.id"],
            name="fk_security_events_tenant_source",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_security_events_organization_id_organizations"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_security_events")),
        sa.UniqueConstraint("organization_id", "id", name="uq_security_events_tenant_id"),
        sa.UniqueConstraint(
            "organization_id", "source_id", "external_event_id", name="uq_security_events_identity"
        ),
    )
    op.create_index(
        "ix_security_events_source_timeline",
        "security_events",
        ["organization_id", "source_id", sa.literal_column("occurred_at DESC")],
        unique=False,
    )
    op.create_index(
        "ix_security_events_tenant_batch",
        "security_events",
        ["organization_id", "ingestion_batch_id"],
        unique=False,
    )
    op.create_index(
        "ix_security_events_tenant_timeline",
        "security_events",
        ["organization_id", sa.literal_column("occurred_at DESC"), "id"],
        unique=False,
    )


def downgrade() -> None:
    # Reverse dependency order preserves restrictive foreign keys during rollback.
    op.drop_index("ix_security_events_tenant_timeline", table_name="security_events")
    op.drop_index("ix_security_events_tenant_batch", table_name="security_events")
    op.drop_index("ix_security_events_source_timeline", table_name="security_events")
    op.drop_table("security_events")
    op.drop_index("ix_outbox_jobs_status_lease", table_name="outbox_jobs")
    op.drop_index(
        "ix_outbox_jobs_pending",
        table_name="outbox_jobs",
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.drop_table("outbox_jobs")
    op.drop_index("ix_source_credentials_prefix", table_name="source_credentials")
    op.drop_table("source_credentials")
    op.drop_index("ix_ingestion_batches_tenant_received", table_name="ingestion_batches")
    op.drop_table("ingestion_batches")
    op.drop_index("ix_security_sources_tenant_status", table_name="security_sources")
    op.drop_table("security_sources")
    op.drop_index("ix_memberships_user_status", table_name="memberships")
    op.drop_table("memberships")
    op.drop_table("users")
    op.drop_table("organizations")
