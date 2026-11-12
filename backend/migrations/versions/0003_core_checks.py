"""Harden credential scopes and outbox row lifecycle invariants.

Revision ID: 0003_core_checks
Revises: 0002_core_domain
"""

from alembic import op

revision: str = "0003_core_checks"
down_revision: str | None = "0002_core_domain"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # Validate existing rows as well as future writes. Do not rewrite operational data.
    op.create_check_constraint(
        op.f("ck_source_credentials_scope_elements"),
        "source_credentials",
        "NOT jsonb_path_exists(to_jsonb(scopes), "
        "'$.** ? (@ == null || @ like_regex \"^[[:space:]]*$\")')",
    )
    op.create_check_constraint(
        op.f("ck_outbox_jobs_processing_worker"),
        "outbox_jobs",
        "status <> 'processing' OR (locked_by IS NOT NULL AND locked_by ~ '[^[:space:]]')",
    )
    op.create_check_constraint(
        op.f("ck_outbox_jobs_completed_timestamp"),
        "outbox_jobs",
        "status <> 'completed' OR completed_at IS NOT NULL",
    )
    op.create_check_constraint(
        op.f("ck_outbox_jobs_pending_attempts"),
        "outbox_jobs",
        "status <> 'pending' OR attempts <= max_attempts",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_outbox_jobs_pending_attempts"), "outbox_jobs", type_="check")
    op.drop_constraint(op.f("ck_outbox_jobs_completed_timestamp"), "outbox_jobs", type_="check")
    op.drop_constraint(op.f("ck_outbox_jobs_processing_worker"), "outbox_jobs", type_="check")
    op.drop_constraint(
        op.f("ck_source_credentials_scope_elements"), "source_credentials", type_="check"
    )
