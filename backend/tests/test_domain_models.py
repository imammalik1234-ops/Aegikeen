from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from typing import get_args
from uuid import uuid4

import pytest
from schema_assertions import assert_schema_matches_metadata
from sqlalchemy import (
    DateTime,
    ForeignKeyConstraint,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError, SAWarning
from sqlalchemy.orm import configure_mappers

from app.db.base import Base
from app.db.models import (
    Incident,
    IncidentActivity,
    IncidentAlert,
    IngestionBatch,
    Membership,
    Organization,
    OutboxJob,
    SecurityEvent,
    SecuritySource,
    SourceCredential,
    User,
)
from app.modules.identity.values import MembershipRole, MembershipStatus, UserStatus
from app.modules.ingestion.values import BatchStatus, EventClass, OutboxStatus
from app.modules.organizations.values import OrganizationStatus
from app.modules.sources.values import SourceStatus

MODELS = (
    Organization,
    User,
    Membership,
    SecuritySource,
    SourceCredential,
    Incident,
    IncidentAlert,
    IncidentActivity,
    IngestionBatch,
    SecurityEvent,
    OutboxJob,
)
NOW = datetime.now(UTC)


def test_registry_and_schema_conventions() -> None:
    configure_mappers()
    assert set(Base.metadata.tables) == {model.__tablename__ for model in MODELS}
    assert len(Base.metadata.tables) == 11
    for table in Base.metadata.tables.values():
        assert all(constraint.name for constraint in table.constraints)
        for column in table.columns:
            if isinstance(column.type, DateTime):
                assert column.type.timezone
        if table.name not in {"organizations", "users"}:
            assert not table.c.organization_id.nullable
        for constraint in table.constraints:
            if isinstance(constraint, ForeignKeyConstraint):
                if constraint.referred_table.name not in {"organizations", "users"}:
                    assert "organization_id" in constraint.column_keys
    assert isinstance(SecurityEvent.__table__.c.raw_payload.type, JSONB)
    assert isinstance(SecurityEvent.__table__.c.normalized_payload.type, JSONB)
    assert "severity" not in SecurityEvent.__table__.c
    assert "request_id" not in IngestionBatch.__table__.c
    assert "credential" not in SourceCredential.__table__.c


@pytest.mark.postgres
def test_migrated_constraints_and_indexes_match_metadata(domain_engine: Engine) -> None:
    with domain_engine.connect() as connection, connection.begin():
        assert_schema_matches_metadata(connection)
        connection.rollback()


@pytest.mark.postgres
@pytest.mark.parametrize(
    "statements",
    [
        [
            "ALTER TABLE security_events DROP CONSTRAINT ck_security_events_raw_payload_object",
            "ALTER TABLE security_events ADD CONSTRAINT ck_security_events_raw_payload_object "
            "CHECK (jsonb_typeof(raw_payload) <> 'array')",
        ],
        [
            "DROP INDEX ix_outbox_jobs_pending",
            "CREATE INDEX ix_outbox_jobs_pending ON outbox_jobs (available_at, created_at) "
            "WHERE status <> 'pending'",
        ],
        ["ALTER TABLE outbox_jobs ALTER COLUMN attempts SET DEFAULT 99"],
        [
            "ALTER TABLE outbox_jobs DROP CONSTRAINT uq_outbox_jobs_dedupe",
            "ALTER TABLE outbox_jobs ADD CONSTRAINT uq_outbox_jobs_dedupe "
            "UNIQUE (organization_id, dedupe_key)",
        ],
        [
            "ALTER TABLE outbox_jobs DROP CONSTRAINT fk_outbox_jobs_tenant_batch",
            "ALTER TABLE outbox_jobs ADD CONSTRAINT fk_outbox_jobs_tenant_batch "
            "FOREIGN KEY (organization_id, ingestion_batch_id) "
            "REFERENCES ingestion_batches (organization_id, id) ON DELETE CASCADE",
        ],
    ],
)
def test_schema_comparison_detects_drift(domain_engine: Engine, statements: list[str]) -> None:
    with domain_engine.connect() as connection, connection.begin():
        for statement in statements:
            connection.exec_driver_sql(statement)
        with pytest.raises(AssertionError):
            assert_schema_matches_metadata(connection)
        connection.rollback()


@pytest.mark.postgres
def test_schema_comparison_normalizes_equivalent_sql(domain_engine: Engine) -> None:
    with domain_engine.connect() as connection, connection.begin():
        connection.exec_driver_sql(
            "ALTER TABLE security_events DROP CONSTRAINT ck_security_events_raw_payload_object"
        )
        connection.exec_driver_sql(
            "ALTER TABLE security_events ADD CONSTRAINT ck_security_events_raw_payload_object "
            "CHECK (((jsonb_typeof((raw_payload))) = CAST('object' AS text)))"
        )
        connection.exec_driver_sql(
            "ALTER TABLE outbox_jobs ALTER COLUMN attempts SET DEFAULT (0::integer)"
        )
        assert_schema_matches_metadata(connection)
        connection.rollback()


@pytest.fixture
def records(domain_engine: Engine):
    with domain_engine.connect() as connection, connection.begin():

        def insert(model, **values):
            return connection.execute(
                model.__table__.insert()
                .values(**values)
                .returning(*model.__table__.primary_key.columns)
            ).first()

        org = insert(Organization, name="Tenant A", slug=f"a-{uuid4().hex}", status="active").id
        other_org = insert(
            Organization, name="Tenant B", slug=f"b-{uuid4().hex}", status="active"
        ).id
        user = insert(
            User, oidc_issuer="https://issuer.example", oidc_subject=uuid4().hex, status="active"
        ).id
        insert(Membership, organization_id=org, user_id=user, role="owner", status="active")
        source = insert(
            SecuritySource,
            organization_id=org,
            name="agent",
            source_type="agent",
            status="active",
            created_by_user_id=user,
        ).id
        other_source = insert(
            SecuritySource,
            organization_id=other_org,
            name="agent",
            source_type="agent",
            status="active",
        ).id
        sibling_source = insert(
            SecuritySource,
            organization_id=org,
            name="sibling",
            source_type="agent",
            status="active",
        ).id
        batch_values = dict(
            organization_id=org,
            source_id=source,
            idempotency_key="batch-key",
            request_hash=b"request-hash",
            status="accepted",
            received_count=1,
            accepted_count=1,
            duplicate_count=0,
            response_snapshot={"status": "accepted"},
        )
        batch = insert(IngestionBatch, **batch_values).id
        other_batch = insert(
            IngestionBatch,
            **{**batch_values, "organization_id": other_org, "source_id": other_source},
        ).id
        incident = insert(
            Incident, organization_id=org, title="Case", severity="high", status="open"
        ).id
        values = {
            Incident: dict(organization_id=org, title="Case", severity="high", status="open"),
            IncidentAlert: dict(organization_id=org, incident_id=incident, alert_id=uuid4()),
            IncidentActivity: dict(
                organization_id=org,
                incident_id=incident,
                actor_user_id=user,
                action="created",
                details={},
                version=1,
            ),
            Organization: dict(name="Another", slug=f"new-{uuid4().hex}", status="active"),
            User: dict(
                oidc_issuer="https://issuer.example", oidc_subject=uuid4().hex, status="active"
            ),
            Membership: dict(
                organization_id=other_org, user_id=user, role="viewer", status="active"
            ),
            SecuritySource: dict(
                organization_id=org, name="new", source_type="agent", status="active"
            ),
            SourceCredential: dict(
                organization_id=org,
                source_id=source,
                credential_prefix="hint",
                credential_hash=b"digest",
                scopes=["events:ingest"],
            ),
            IngestionBatch: {**batch_values, "idempotency_key": "new-key"},
            SecurityEvent: dict(
                organization_id=org,
                source_id=source,
                ingestion_batch_id=batch,
                external_event_id="event-1",
                event_class="process",
                event_type="process.started",
                schema_version="1.0",
                occurred_at=NOW,
                raw_payload={
                    "schema_version": "1.0",
                    "external_event_id": "event-1",
                    "event_class": "process",
                    "event_type": "process.started",
                    "occurred_at": NOW.isoformat(),
                    "payload": {"pid": 42},
                },
                payload_hash=b"event-hash",
            ),
            OutboxJob: dict(
                organization_id=org,
                ingestion_batch_id=batch,
                job_type="event_batch.process",
                dedupe_key=str(batch),
                status="pending",
                max_attempts=5,
            ),
        }
        yield (
            connection,
            insert,
            values,
            dict(
                org=org,
                other_org=other_org,
                user=user,
                source=source,
                other_source=other_source,
                sibling_source=sibling_source,
                batch=batch,
                other_batch=other_batch,
            ),
        )
        connection.rollback()


def rejected(connection: Connection, insert, model, values, constraint: str | set[str]) -> None:
    with pytest.raises(IntegrityError) as error, connection.begin_nested():
        insert(model, **values)
    expected = {constraint} if isinstance(constraint, str) else constraint
    assert error.value.orig.diag.constraint_name in expected


@pytest.mark.postgres
@pytest.mark.parametrize(
    ("model", "constraint"),
    [
        (Membership, "pk_memberships"),
        (SourceCredential, "uq_source_credentials_hash"),
        (IngestionBatch, "uq_ingestion_batches_idempotency"),
        (SecurityEvent, "uq_security_events_identity"),
        (OutboxJob, "uq_outbox_jobs_dedupe"),
        (Organization, "uq_organizations_slug"),
        (User, "uq_users_oidc_identity"),
        (SecuritySource, "uq_security_sources_tenant_name"),
    ],
)
def test_uniqueness(records, model, constraint) -> None:
    connection, insert, values, _ = records
    insert(model, **values[model])
    rejected(connection, insert, model, values[model], constraint)


@pytest.mark.postgres
@pytest.mark.parametrize(
    ("model", "field", "reference", "constraint"),
    [
        (SourceCredential, "source_id", "other_source", "fk_source_credentials_tenant_source"),
        (IngestionBatch, "source_id", "other_source", "fk_ingestion_batches_tenant_source"),
        (
            SecurityEvent,
            "source_id",
            "other_source",
            {"fk_security_events_tenant_source", "fk_security_events_batch_source"},
        ),
        (SecurityEvent, "ingestion_batch_id", "other_batch", "fk_security_events_tenant_batch"),
        (SecurityEvent, "source_id", "sibling_source", "fk_security_events_batch_source"),
        (OutboxJob, "ingestion_batch_id", "other_batch", "fk_outbox_jobs_tenant_batch"),
    ],
)
def test_tenant_foreign_keys(records, model, field, reference, constraint) -> None:
    connection, insert, values, ids = records
    rejected(connection, insert, model, {**values[model], field: ids[reference]}, constraint)


@pytest.mark.postgres
def test_creator_requires_same_tenant_membership(records) -> None:
    connection, insert, values, ids = records
    rejected(
        connection,
        insert,
        SecuritySource,
        {
            **values[SecuritySource],
            "organization_id": ids["other_org"],
            "created_by_user_id": ids["user"],
        },
        "fk_security_sources_creator_membership",
    )


@pytest.mark.postgres
@pytest.mark.parametrize(
    ("model", "changes", "constraint"),
    [
        (Organization, {"status": "bad"}, "status"),
        (Organization, {"name": " "}, "name_nonempty"),
        (Organization, {"slug": " "}, "slug_format"),
        (User, {"status": "bad"}, "status"),
        (User, {"oidc_issuer": " "}, "issuer_nonempty"),
        (User, {"oidc_subject": " "}, "subject_nonempty"),
        (Membership, {"role": "root"}, "role"),
        (Membership, {"status": "bad"}, "status"),
        (SecuritySource, {"status": "bad"}, "status"),
        (SecuritySource, {"name": " "}, "name_nonempty"),
        (SecuritySource, {"source_type": " "}, "source_type_nonempty"),
        (SourceCredential, {"scopes": []}, "scopes_nonempty"),
        (SourceCredential, {"scopes": [None]}, "scope_elements"),
        (SourceCredential, {"scopes": [""]}, "scope_elements"),
        (SourceCredential, {"scopes": [" \t\n"]}, "scope_elements"),
        (SourceCredential, {"scopes": ["custom:scope", None]}, "scope_elements"),
        (SourceCredential, {"scopes": ["custom:scope", " "]}, "scope_elements"),
        (SourceCredential, {"created_at": NOW, "expires_at": NOW}, "expiry"),
        (IngestionBatch, {"status": "bad"}, "status"),
        (IngestionBatch, {"received_count": -1, "accepted_count": -1}, "counts_nonnegative"),
        (IngestionBatch, {"duplicate_count": 1}, "counts_total"),
        (SecurityEvent, {"event_class": "bad"}, "event_class"),
        (SecurityEvent, {"raw_payload": []}, "raw_payload_object"),
        (OutboxJob, {"status": "bad"}, "status"),
        (OutboxJob, {"attempts": -1}, "attempts_nonnegative"),
        (OutboxJob, {"max_attempts": 0}, "max_attempts_positive"),
        (OutboxJob, {"status": "processing"}, "processing_lease"),
        (OutboxJob, {"status": "processing", "lease_expires_at": NOW}, "processing_worker"),
        (
            OutboxJob,
            {"status": "processing", "lease_expires_at": NOW, "locked_by": " \t\n"},
            "processing_worker",
        ),
        (OutboxJob, {"status": "completed"}, "completed_timestamp"),
        (OutboxJob, {"attempts": 6}, "pending_attempts"),
    ],
)
def test_row_checks(records, model, changes, constraint) -> None:
    connection, insert, values, _ = records
    rejected(
        connection,
        insert,
        model,
        {**values[model], **changes},
        f"ck_{model.__tablename__}_{constraint}",
    )


@pytest.mark.postgres
def test_scoped_identities_and_persisted_envelope(records) -> None:
    connection, insert, values, ids = records
    first = insert(SecurityEvent, **values[SecurityEvent]).id
    second = insert(
        SecurityEvent,
        **{
            **values[SecurityEvent],
            "organization_id": ids["other_org"],
            "source_id": ids["other_source"],
            "ingestion_batch_id": ids["other_batch"],
        },
    ).id
    assert first != second
    event = connection.execute(
        select(SecurityEvent.__table__).where(SecurityEvent.id == first)
    ).one()
    assert event.raw_payload == values[SecurityEvent]["raw_payload"]
    assert event.payload_hash == b"event-hash"
    assert event.normalized_payload is None
    assert event.received_at.utcoffset() is not None
    assert event.occurred_at.astimezone(UTC) == NOW
    assert event.id != ids["batch"]
    insert(IngestionBatch, **values[IngestionBatch])
    insert(IngestionBatch, **{**values[IngestionBatch], "source_id": ids["sibling_source"]})
    insert(OutboxJob, **values[OutboxJob])
    insert(
        OutboxJob,
        **{
            **values[OutboxJob],
            "organization_id": ids["other_org"],
            "ingestion_batch_id": ids["other_batch"],
        },
    )


@pytest.mark.postgres
@pytest.mark.parametrize("status", ["pending", "processing", "completed", "dead_letter"])
def test_outbox_lifecycle_storage(records, status) -> None:
    connection, insert, values, _ = records
    job = insert(
        OutboxJob,
        **{
            **values[OutboxJob],
            "status": status,
            "attempts": 2,
            "locked_by": "worker-1",
            "lease_expires_at": NOW + timedelta(minutes=1),
            "last_error_code": "RETRYABLE",
            "last_error_at": NOW,
            "completed_at": NOW if status == "completed" else None,
        },
    ).id
    row = connection.execute(select(OutboxJob.__table__).where(OutboxJob.id == job)).one()
    assert row.status == status
    assert row.attempts == 2 and row.locked_by == "worker-1"


@pytest.mark.postgres
@pytest.mark.parametrize("model", MODELS[2:])
def test_tenant_id_is_required(records, model) -> None:
    connection, insert, values, _ = records
    with pytest.raises(IntegrityError) as error, connection.begin_nested():
        insert(model, **{**values[model], "organization_id": None})
    assert error.value.orig.sqlstate == "23502"
    assert error.value.orig.diag.column_name == "organization_id"


@pytest.mark.postgres
def test_batch_event_and_outbox_rollback_together(records) -> None:
    connection, insert, values, _ = records
    with pytest.raises(IntegrityError), connection.begin_nested():
        batch = insert(IngestionBatch, **values[IngestionBatch]).id
        event = insert(SecurityEvent, **{**values[SecurityEvent], "ingestion_batch_id": batch}).id
        job = insert(OutboxJob, **{**values[OutboxJob], "ingestion_batch_id": batch}).id
        # A failure in the same transaction must not leave orphaned acceptance/work.
        insert(OutboxJob, **{**values[OutboxJob], "ingestion_batch_id": batch})
    for model, identifier in [(IngestionBatch, batch), (SecurityEvent, event), (OutboxJob, job)]:
        assert connection.scalar(select(model.id).where(model.id == identifier)) is None


@pytest.mark.postgres
@pytest.mark.parametrize(
    ("model", "changes", "constraint"),
    [
        (SourceCredential, {"source_id": "other_source"}, "fk_source_credentials_tenant_source"),
        (IngestionBatch, {"source_id": "other_source"}, "fk_ingestion_batches_tenant_source"),
        (SecurityEvent, {"ingestion_batch_id": "other_batch"}, "fk_security_events_tenant_batch"),
        (SecurityEvent, {"source_id": "sibling_source"}, "fk_security_events_batch_source"),
        (OutboxJob, {"ingestion_batch_id": "other_batch"}, "fk_outbox_jobs_tenant_batch"),
        (
            SecuritySource,
            {"organization_id": "other_org", "created_by_user_id": "user"},
            "fk_security_sources_creator_membership",
        ),
    ],
)
def test_cross_tenant_updates(records, model, changes, constraint) -> None:
    connection, insert, values, ids = records
    identifier = insert(model, **values[model]).id
    with pytest.raises(IntegrityError) as error, connection.begin_nested():
        connection.execute(
            model.__table__.update()
            .where(model.id == identifier)
            .values(**{field: ids[reference] for field, reference in changes.items()})
        )
    assert error.value.orig.sqlstate == "23503"
    assert error.value.orig.diag.constraint_name == constraint


@pytest.mark.postgres
@pytest.mark.parametrize("parent", [Organization, User, Membership, SecuritySource, IngestionBatch])
def test_referenced_parent_delete_is_restricted(records, parent) -> None:
    connection, insert, values, ids = records
    insert(SecurityEvent, **values[SecurityEvent])
    insert(SourceCredential, **values[SourceCredential])
    insert(OutboxJob, **values[OutboxJob])
    table = parent.__table__
    if parent is Membership:
        predicate = (table.c.organization_id == ids["org"]) & (table.c.user_id == ids["user"])
    else:
        key = {
            Organization: "org",
            User: "user",
            SecuritySource: "source",
            IngestionBatch: "batch",
        }[parent]
        predicate = table.c.id == ids[key]
    with pytest.raises(IntegrityError) as error, connection.begin_nested():
        connection.execute(table.delete().where(predicate))
    assert error.value.orig.sqlstate == "23503"
    assert connection.scalar(select(table).where(predicate)) is not None


@pytest.mark.postgres
@pytest.mark.parametrize("payload_hash", [b"event-hash", b"changed-content-hash"])
def test_external_event_identity_conflicts_across_batches(records, payload_hash) -> None:
    connection, insert, values, _ = records
    insert(SecurityEvent, **values[SecurityEvent])
    batch = insert(IngestionBatch, **values[IngestionBatch]).id
    rejected(
        connection,
        insert,
        SecurityEvent,
        {**values[SecurityEvent], "ingestion_batch_id": batch, "payload_hash": payload_hash},
        "uq_security_events_identity",
    )


@pytest.mark.postgres
def test_outbox_job_types_have_independent_dedupe_namespaces(records) -> None:
    connection, insert, values, _ = records
    first = insert(OutboxJob, **values[OutboxJob]).id
    second = insert(OutboxJob, **{**values[OutboxJob], "job_type": "another.job"}).id
    assert first != second
    assert connection.scalar(select(OutboxJob.id).where(OutboxJob.id == first)) == first
    assert connection.scalar(select(OutboxJob.id).where(OutboxJob.id == second)) == second


REQUIRED_REFERENCES = [(model, "organization_id") for model in MODELS[2:]] + [
    (Membership, "user_id"),
    (SourceCredential, "source_id"),
    (IngestionBatch, "source_id"),
    (SecurityEvent, "source_id"),
    (SecurityEvent, "ingestion_batch_id"),
    (OutboxJob, "ingestion_batch_id"),
    (IncidentAlert, "incident_id"),
    (IncidentAlert, "alert_id"),
    (IncidentActivity, "incident_id"),
]


@pytest.mark.postgres
@pytest.mark.parametrize(("model", "field"), REQUIRED_REFERENCES)
@pytest.mark.parametrize("omitted", [False, True])
def test_missing_or_null_reference_columns(records, model, field, omitted) -> None:
    connection, insert, values, _ = records
    data = {**values[model], field: None}
    if omitted:
        del data[field]
    # SQLAlchemy warns about missing composite PK components before PostgreSQL rejects them.
    warning = (
        pytest.warns(SAWarning, match="primary key")
        if omitted and model.__table__.c[field].primary_key
        else nullcontext()
    )
    with warning, pytest.raises(IntegrityError) as error, connection.begin_nested():
        insert(model, **data)
    assert error.value.orig.sqlstate == "23502"
    assert error.value.orig.diag.column_name == field


@pytest.mark.postgres
@pytest.mark.parametrize(
    ("status", "attempts"),
    [
        ("pending", 0),
        ("pending", 5),
        ("processing", 5),
        ("completed", 5),
        ("dead_letter", 6),
    ],
)
def test_outbox_lifecycle_boundaries(records, status, attempts) -> None:
    _, insert, values, _ = records
    insert(
        OutboxJob,
        **{
            **values[OutboxJob],
            "status": status,
            "attempts": attempts,
            "locked_by": "worker-1" if status == "processing" else None,
            "lease_expires_at": NOW if status == "processing" else None,
            "completed_at": NOW if status == "completed" else None,
        },
    )


@pytest.mark.postgres
@pytest.mark.parametrize(
    "scopes", [["custom:scope"], ["admin:all"], ["a,b", "x:y"], [["valid", None]]]
)
def test_scope_elements_without_an_allowlist(records, scopes) -> None:
    connection, insert, values, _ = records
    if isinstance(scopes[0], list):
        rejected(
            connection,
            insert,
            SourceCredential,
            {**values[SourceCredential], "scopes": scopes},
            "ck_source_credentials_scope_elements",
        )
    else:
        insert(SourceCredential, **{**values[SourceCredential], "scopes": scopes})


VALUE_FIELDS = [
    (Organization, "status", OrganizationStatus),
    (User, "status", UserStatus),
    (Membership, "role", MembershipRole),
    (Membership, "status", MembershipStatus),
    (SecuritySource, "status", SourceStatus),
    (IngestionBatch, "status", BatchStatus),
    (SecurityEvent, "event_class", EventClass),
    (OutboxJob, "status", OutboxStatus),
]


@pytest.mark.postgres
@pytest.mark.parametrize(
    ("model", "field", "value_type", "value"),
    [
        (model, field, value_type, value)
        for model, field, value_type in VALUE_FIELDS
        for value in get_args(value_type)
    ],
)
def test_all_typed_values_are_accepted(records, model, field, value_type, value) -> None:
    _, insert, values, _ = records
    data = {**values[model], field: value}
    if model is OutboxJob:
        data.update(locked_by="worker-1", lease_expires_at=NOW, completed_at=NOW)
    insert(model, **data)


@pytest.mark.postgres
def test_updated_at_responsibility_for_sqlalchemy_and_raw_sql(records) -> None:
    connection, _, _, ids = records
    old_time = NOW - timedelta(days=1)
    connection.execute(
        text("UPDATE organizations SET updated_at=:old WHERE id=:id"),
        {"old": old_time, "id": ids["org"]},
    )
    connection.execute(
        Organization.__table__.update()
        .where(Organization.id == ids["org"])
        .values(name="SQLAlchemy writer")
    )
    assert (
        connection.scalar(select(Organization.updated_at).where(Organization.id == ids["org"]))
        > old_time
    )
    connection.execute(
        text("UPDATE organizations SET updated_at=:old WHERE id=:id"),
        {"old": old_time, "id": ids["org"]},
    )
    connection.execute(
        text("UPDATE organizations SET name='Raw SQL writer' WHERE id=:id"), {"id": ids["org"]}
    )
    assert (
        connection.scalar(select(Organization.updated_at).where(Organization.id == ids["org"]))
        == old_time
    )
