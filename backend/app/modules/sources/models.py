from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.mixins import CreatedAt, TenantOwned, UpdatedAt, UUIDPrimaryKey
from app.modules.sources.values import SourceStatus


class SecuritySource(UUIDPrimaryKey, TenantOwned, CreatedAt, UpdatedAt, Base):
    __tablename__ = "security_sources"
    __table_args__ = (
        UniqueConstraint("organization_id", "id", name="uq_security_sources_tenant_id"),
        UniqueConstraint("organization_id", "name", name="uq_security_sources_tenant_name"),
        ForeignKeyConstraint(
            ["organization_id", "created_by_user_id"],
            ["memberships.organization_id", "memberships.user_id"],
            name="fk_security_sources_creator_membership",
        ),
        CheckConstraint("status IN ('active', 'disabled')", name="status"),
        CheckConstraint("length(trim(name)) > 0", name="name_nonempty"),
        CheckConstraint("length(trim(source_type)) > 0", name="source_type_nonempty"),
        Index("ix_security_sources_tenant_status", "organization_id", "status"),
    )

    name: Mapped[str] = mapped_column(String(160))
    source_type: Mapped[str] = mapped_column(String(40))
    status: Mapped[SourceStatus] = mapped_column(String(20))
    created_by_user_id: Mapped[UUID | None]
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SourceCredential(UUIDPrimaryKey, TenantOwned, CreatedAt, Base):
    __tablename__ = "source_credentials"
    __table_args__ = (
        UniqueConstraint("credential_hash", name="uq_source_credentials_hash"),
        ForeignKeyConstraint(
            ["organization_id", "source_id"],
            ["security_sources.organization_id", "security_sources.id"],
            name="fk_source_credentials_tenant_source",
        ),
        CheckConstraint("cardinality(scopes) > 0", name="scopes_nonempty"),
        CheckConstraint(
            "NOT jsonb_path_exists(to_jsonb(scopes), "
            "'$.** ? (@ == null || @ like_regex \"^[[:space:]]*$\")')",
            name="scope_elements",
        ),
        CheckConstraint("expires_at IS NULL OR expires_at > created_at", name="expiry"),
        Index("ix_source_credentials_prefix", "credential_prefix"),
    )

    source_id: Mapped[UUID]
    credential_prefix: Mapped[str] = mapped_column(String(24))
    credential_hash: Mapped[bytes] = mapped_column(LargeBinary)
    scopes: Mapped[list[str]] = mapped_column(ARRAY(Text))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
