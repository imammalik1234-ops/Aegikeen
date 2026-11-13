from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.mixins import CreatedAt, UpdatedAt, UUIDPrimaryKey
from app.modules.identity.values import MembershipRole, MembershipStatus, UserStatus


class User(UUIDPrimaryKey, CreatedAt, Base):
    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("oidc_issuer", "oidc_subject", name="uq_users_oidc_identity"),
        CheckConstraint("status IN ('active', 'disabled')", name="status"),
        CheckConstraint("length(trim(oidc_issuer)) > 0", name="issuer_nonempty"),
        CheckConstraint("length(trim(oidc_subject)) > 0", name="subject_nonempty"),
    )

    oidc_issuer: Mapped[str] = mapped_column(Text)
    oidc_subject: Mapped[str] = mapped_column(Text)
    email: Mapped[str | None] = mapped_column(Text)
    display_name: Mapped[str | None] = mapped_column(Text)
    status: Mapped[UserStatus] = mapped_column(String(20))


class Membership(CreatedAt, UpdatedAt, Base):
    __tablename__ = "memberships"
    __table_args__ = (
        CheckConstraint("role IN ('owner', 'admin', 'analyst', 'viewer')", name="role"),
        CheckConstraint("status IN ('invited', 'active', 'suspended')", name="status"),
        Index("ix_memberships_user_status", "user_id", "status"),
    )

    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id"), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    role: Mapped[MembershipRole] = mapped_column(String(20))
    status: Mapped[MembershipStatus] = mapped_column(String(20))
