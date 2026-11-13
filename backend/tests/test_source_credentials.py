import hashlib
import hmac
import logging
import traceback
from datetime import UTC, datetime, timedelta, timezone
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy import event as sa_event
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.db.models import Membership, Organization, SecuritySource, SourceCredential, User
from app.modules.identity.principals import AuthorizedSourceManagementPrincipal
from app.modules.ingestion.service import VerifiedSourceContext
from app.modules.sources.errors import SourceCredentialError
from app.modules.sources.service import SourceCredentialService
from app.modules.sources.tokens import TOKEN_PREFIX, generate_token
from app.modules.sources.values import EVENTS_INGEST

pytestmark = pytest.mark.postgres


@pytest.fixture
def credentials(domain_engine):
    orgs, sources, actors = [uuid4(), uuid4()], [uuid4(), uuid4()], [uuid4(), uuid4()]
    with domain_engine.begin() as connection:
        for org, source, actor in zip(orgs, sources, actors, strict=True):
            connection.execute(
                Organization.__table__.insert().values(
                    id=org, name="Credential test", slug=f"credential-{org.hex}", status="active"
                )
            )
            connection.execute(
                User.__table__.insert().values(
                    id=actor,
                    oidc_issuer="https://issuer.example",
                    oidc_subject=actor.hex,
                    status="active",
                )
            )
            connection.execute(
                Membership.__table__.insert().values(
                    organization_id=org, user_id=actor, role="admin", status="active"
                )
            )
            connection.execute(
                SecuritySource.__table__.insert().values(
                    id=source,
                    organization_id=org,
                    name="agent",
                    source_type="agent",
                    status="active",
                )
            )
    principals = [
        AuthorizedSourceManagementPrincipal(org, actor)
        for org, actor in zip(orgs, actors, strict=True)
    ]
    clock = [datetime(2026, 11, 12, 8, 0, tzinfo=UTC)]
    sessions = sessionmaker(bind=domain_engine, autoflush=False, expire_on_commit=False)
    service = SourceCredentialService(sessions, clock=lambda: clock[0])
    try:
        yield domain_engine, sessions, service, principals, sources, clock
    finally:
        # All data belongs to this fixture's tenants in the disposable database.
        with domain_engine.begin() as connection:
            for model in (SourceCredential, SecuritySource, Membership):
                connection.execute(model.__table__.delete().where(model.organization_id.in_(orgs)))
            connection.execute(User.__table__.delete().where(User.id.in_(actors)))
            connection.execute(Organization.__table__.delete().where(Organization.id.in_(orgs)))


def issue(fixture):
    _, _, service, principals, sources, _ = fixture
    return service.issue(principals[0], sources[0], scopes=[EVENTS_INGEST], expires_at=None)


def stored(engine, credential_id):
    with engine.connect() as connection:
        return connection.execute(
            select(SourceCredential.__table__).where(SourceCredential.id == credential_id)
        ).one()


def credential_count(engine, principal):
    with engine.connect() as connection:
        return connection.scalar(
            select(func.count())
            .select_from(SourceCredential)
            .where(SourceCredential.organization_id == principal.organization_id)
        )


def test_successful_issue_verify_and_digest_only_persistence(credentials, caplog) -> None:
    engine, _, service, principals, sources, _ = credentials
    # Even SQL statement/parameter logging must never receive the plaintext token.
    with caplog.at_level(logging.INFO, logger="sqlalchemy.engine"):
        issued = issue(credentials)
        verified = service.verify(issued.secret)
    row = stored(engine, issued.credential_id)
    assert row.credential_hash == hashlib.sha256(issued.secret.encode("ascii")).digest()
    assert len(row.credential_hash) == 32
    assert row.credential_prefix == TOKEN_PREFIX
    assert row.scopes == [EVENTS_INGEST] and row.revoked_at is None and row.expires_at is None
    assert row.organization_id == principals[0].organization_id and row.source_id == sources[0]
    assert issued.secret not in repr(row) + repr(issued) + str(issued) + caplog.text
    assert issued.secret.encode() not in row.credential_hash
    assert verified.organization_id == principals[0].organization_id
    assert verified.source_id == sources[0] and verified.credential_id == issued.credential_id
    assert verified.scopes == frozenset({EVENTS_INGEST})
    assert isinstance(verified, VerifiedSourceContext)
    assert not hasattr(verified, "secret") and not hasattr(verified, "credential_hash")


def test_verification_uses_constant_time_digest_comparison(credentials, monkeypatch) -> None:
    _, _, service, _, _, _ = credentials
    issued = issue(credentials)
    compare = Mock(wraps=hmac.compare_digest)
    monkeypatch.setattr("app.modules.sources.service.hmac.compare_digest", compare)
    service.verify(issued.secret)
    digest = hashlib.sha256(issued.secret.encode("ascii")).digest()
    compare.assert_called_once_with(digest, digest)
    monkeypatch.setattr("app.modules.sources.service.hmac.compare_digest", Mock(return_value=False))
    with pytest.raises(SourceCredentialError, match="SOURCE_CREDENTIAL_INVALID"):
        service.verify(issued.secret)


def test_unknown_well_formed_token_is_invalid(credentials) -> None:
    _, _, service, _, _, _ = credentials
    with pytest.raises(SourceCredentialError, match="SOURCE_CREDENTIAL_INVALID"):
        service.verify(generate_token().secret)


def test_malformed_token_is_rejected_before_database_access() -> None:
    sessions = Mock(side_effect=AssertionError("database used for malformed token"))
    with pytest.raises(SourceCredentialError, match="SOURCE_CREDENTIAL_INVALID"):
        SourceCredentialService(sessions).verify("DO_NOT_ECHO")
    sessions.assert_not_called()


def test_rotation_keeps_both_credentials_until_explicit_revocation(credentials) -> None:
    engine, _, service, principals, sources, clock = credentials
    old, replacement = issue(credentials), issue(credentials)
    assert old.secret != replacement.secret and old.credential_id != replacement.credential_id
    assert credential_count(engine, principals[0]) == 2
    service.verify(old.secret)
    service.verify(replacement.secret)
    service.revoke(principals[0], sources[0], old.credential_id)
    revoked_at = stored(engine, old.credential_id).revoked_at
    clock[0] += timedelta(minutes=1)
    service.revoke(principals[0], sources[0], old.credential_id)
    assert stored(engine, old.credential_id).revoked_at == revoked_at
    with pytest.raises(SourceCredentialError, match="SOURCE_CREDENTIAL_INVALID"):
        service.verify(old.secret)
    assert service.verify(replacement.secret).credential_id == replacement.credential_id


def test_expiry_is_explicit_utc_and_exclusive_at_the_deadline(credentials) -> None:
    engine, _, service, principals, sources, clock = credentials
    expiry = (clock[0] + timedelta(hours=1)).astimezone(timezone(timedelta(hours=8)))
    issued = service.issue(principals[0], sources[0], scopes=[EVENTS_INGEST], expires_at=expiry)
    assert (
        issued.expires_at.tzinfo is UTC
        and stored(engine, issued.credential_id).expires_at == expiry
    )
    clock[0] = expiry.astimezone(UTC) - timedelta(microseconds=1)
    service.verify(issued.secret)
    clock[0] += timedelta(microseconds=1)
    with pytest.raises(SourceCredentialError, match="SOURCE_CREDENTIAL_INVALID"):
        service.verify(issued.secret)


@pytest.mark.parametrize("expiry_offset", [timedelta(0), timedelta(seconds=-1)])
def test_cannot_issue_an_already_expired_credential(credentials, expiry_offset) -> None:
    engine, _, service, principals, sources, clock = credentials
    with pytest.raises(SourceCredentialError, match="CREDENTIAL_EXPIRY_INVALID"):
        service.issue(
            principals[0], sources[0], scopes=[EVENTS_INGEST], expires_at=clock[0] + expiry_offset
        )
    assert credential_count(engine, principals[0]) == 0


def test_expiry_argument_cannot_be_omitted_and_naive_values_do_not_touch_database(
    credentials,
) -> None:
    _, _, _, principals, sources, _ = credentials
    sessions = Mock(side_effect=AssertionError("database used for invalid expiry"))
    service = SourceCredentialService(sessions)
    with pytest.raises(TypeError, match="expires_at"):
        service.issue(principals[0], sources[0], scopes=[EVENTS_INGEST])
    with pytest.raises(SourceCredentialError, match="CREDENTIAL_EXPIRY_INVALID"):
        service.issue(
            principals[0], sources[0], scopes=[EVENTS_INGEST], expires_at=datetime(2026, 11, 12)
        )
    sessions.assert_not_called()


@pytest.mark.parametrize("inactive", ["organization", "source"])
def test_suspension_or_disablement_blocks_issue_and_verify_without_revoking(
    credentials, inactive
) -> None:
    engine, _, service, principals, sources, _ = credentials
    issued = issue(credentials)
    model = Organization if inactive == "organization" else SecuritySource
    identifier = principals[0].organization_id if inactive == "organization" else sources[0]
    status = "suspended" if inactive == "organization" else "disabled"
    with engine.begin() as connection:
        connection.execute(
            model.__table__.update().where(model.id == identifier).values(status=status)
        )
    with pytest.raises(SourceCredentialError, match="SOURCE_INGESTION_FORBIDDEN"):
        issue(credentials)
    with pytest.raises(SourceCredentialError, match="SOURCE_INGESTION_FORBIDDEN"):
        service.verify(issued.secret)
    assert credential_count(engine, principals[0]) == 1
    assert stored(engine, issued.credential_id).revoked_at is None
    with engine.begin() as connection:
        connection.execute(
            model.__table__.update().where(model.id == identifier).values(status="active")
        )
    assert service.verify(issued.secret).credential_id == issued.credential_id


def test_explicit_revocation_is_possible_during_suspension(credentials) -> None:
    engine, _, service, principals, sources, _ = credentials
    issued = issue(credentials)
    with engine.begin() as connection:
        connection.execute(
            Organization.__table__.update()
            .where(Organization.id == principals[0].organization_id)
            .values(status="suspended")
        )
        connection.execute(
            SecuritySource.__table__.update()
            .where(SecuritySource.id == sources[0])
            .values(status="disabled")
        )
    service.revoke(principals[0], sources[0], issued.credential_id)
    assert stored(engine, issued.credential_id).revoked_at is not None


@pytest.mark.parametrize(
    "scopes", [[], [""], [None], ["admin:all"], ["*"], ["events:*"], [EVENTS_INGEST, EVENTS_INGEST]]
)
def test_invalid_issuance_scopes_are_rejected_before_a_session(credentials, scopes) -> None:
    _, _, _, principals, sources, _ = credentials
    sessions = Mock(side_effect=AssertionError("database used for invalid scopes"))
    with pytest.raises(SourceCredentialError, match="CREDENTIAL_SCOPES_INVALID"):
        SourceCredentialService(sessions).issue(
            principals[0], sources[0], scopes=scopes, expires_at=None
        )
    sessions.assert_not_called()


@pytest.mark.parametrize(
    "scopes", [["admin:all"], ["*"], ["unknown"], [EVENTS_INGEST, EVENTS_INGEST]]
)
def test_verification_revalidates_scopes_stored_by_other_writers(credentials, scopes) -> None:
    engine, _, service, _, _, _ = credentials
    issued = issue(credentials)
    with engine.begin() as connection:
        connection.execute(
            SourceCredential.__table__.update()
            .where(SourceCredential.id == issued.credential_id)
            .values(scopes=scopes)
        )
    with pytest.raises(SourceCredentialError, match="SOURCE_INGESTION_FORBIDDEN"):
        service.verify(issued.secret)


@pytest.mark.parametrize("role", ["owner", "admin", "analyst", "viewer"])
def test_already_authorized_principal_does_not_infer_permission_from_role(
    credentials, role
) -> None:
    engine, _, service, principals, sources, _ = credentials
    with engine.begin() as connection:
        connection.execute(
            Membership.__table__.update()
            .where(
                Membership.organization_id == principals[0].organization_id,
                Membership.user_id == principals[0].user_id,
            )
            .values(role=role)
        )
    issued = issue(credentials)
    service.revoke(principals[0], sources[0], issued.credential_id)


@pytest.mark.parametrize("state", ["missing", "invited", "suspended", "disabled_user"])
@pytest.mark.parametrize("operation", ["issue", "revoke"])
def test_management_rechecks_current_membership(credentials, state, operation) -> None:
    engine, _, service, principals, sources, _ = credentials
    issued = issue(credentials)
    with engine.begin() as connection:
        membership = Membership.__table__
        predicate = (Membership.organization_id == principals[0].organization_id) & (
            Membership.user_id == principals[0].user_id
        )
        if state == "missing":
            connection.execute(membership.delete().where(predicate))
        elif state == "disabled_user":
            connection.execute(
                User.__table__.update()
                .where(User.id == principals[0].user_id)
                .values(status="disabled")
            )
        else:
            connection.execute(membership.update().where(predicate).values(status=state))
    with pytest.raises(SourceCredentialError, match="CREDENTIAL_MANAGEMENT_FORBIDDEN"):
        if operation == "issue":
            issue(credentials)
        else:
            service.revoke(principals[0], sources[0], issued.credential_id)
    assert credential_count(engine, principals[0]) == 1
    assert stored(engine, issued.credential_id).revoked_at is None


def test_raw_identity_and_caller_boolean_are_not_authorization(credentials) -> None:
    engine, _, service, principals, sources, _ = credentials
    for untrusted in (
        principals[0].user_id,
        True,
        {"user_id": principals[0].user_id, "authorized": True},
    ):
        with pytest.raises(SourceCredentialError, match="CREDENTIAL_MANAGEMENT_FORBIDDEN"):
            service.issue(untrusted, sources[0], scopes=[EVENTS_INGEST], expires_at=None)
        with pytest.raises(SourceCredentialError, match="CREDENTIAL_MANAGEMENT_FORBIDDEN"):
            service.revoke(untrusted, sources[0], uuid4())
    assert credential_count(engine, principals[0]) == 0


def test_cross_organization_actor_source_and_credential_references_are_rejected(
    credentials,
) -> None:
    engine, _, service, principals, sources, _ = credentials
    issued = issue(credentials)
    with pytest.raises(SourceCredentialError, match="SOURCE_INGESTION_FORBIDDEN"):
        service.issue(principals[0], sources[1], scopes=[EVENTS_INGEST], expires_at=None)
    # A typed upstream principal cannot override the current tenant membership.
    foreign = AuthorizedSourceManagementPrincipal(
        principals[1].organization_id, principals[0].user_id
    )
    with pytest.raises(SourceCredentialError, match="CREDENTIAL_MANAGEMENT_FORBIDDEN"):
        service.issue(foreign, sources[1], scopes=[EVENTS_INGEST], expires_at=None)
    with pytest.raises(SourceCredentialError, match="SOURCE_CREDENTIAL_INVALID"):
        service.revoke(principals[1], sources[1], issued.credential_id)
    assert stored(engine, issued.credential_id).revoked_at is None
    with engine.connect() as connection, connection.begin():
        with pytest.raises(IntegrityError) as error, connection.begin_nested():
            connection.execute(
                SourceCredential.__table__.insert().values(
                    organization_id=principals[0].organization_id,
                    source_id=sources[1],
                    credential_hash=bytes(32),
                    credential_prefix=TOKEN_PREFIX,
                    scopes=[EVENTS_INGEST],
                )
            )
        assert error.value.orig.diag.constraint_name == "fk_source_credentials_tenant_source"


@pytest.mark.parametrize("failure", ["insert", "commit"])
def test_failed_issuance_rolls_back_and_does_not_expose_secret(
    credentials, failure, monkeypatch, caplog
) -> None:
    engine, sessions, service, principals, sources, _ = credentials
    generated = generate_token()
    monkeypatch.setattr("app.modules.sources.service.generate_token", lambda: generated)

    def fail_insert(connection, cursor, statement, parameters, context, executemany):
        if failure == "insert" and statement.startswith("INSERT INTO source_credentials"):
            connection.exec_driver_sql("SELECT 1 / 0")

    def fail_commit(session):
        if failure == "commit":
            session.connection().exec_driver_sql("SELECT 1 / 0")

    sa_event.listen(engine, "before_cursor_execute", fail_insert)
    sa_event.listen(sessions, "before_commit", fail_commit)
    try:
        with caplog.at_level(logging.INFO, logger="sqlalchemy.engine"):
            with pytest.raises(SourceCredentialError) as error:
                issue(credentials)
    finally:
        sa_event.remove(engine, "before_cursor_execute", fail_insert)
        sa_event.remove(sessions, "before_commit", fail_commit)
    assert error.value.code == "CREDENTIAL_STORAGE_UNAVAILABLE"
    assert generated.secret not in caplog.text + "".join(traceback.format_exception(error.value))
    assert credential_count(engine, principals[0]) == 0
    assert not hasattr(error.value, "secret")


def test_failed_revocation_rolls_back(credentials) -> None:
    engine, sessions, service, principals, sources, _ = credentials
    issued = issue(credentials)

    def fail_commit(session):
        session.connection().exec_driver_sql("SELECT 1 / 0")

    sa_event.listen(sessions, "before_commit", fail_commit)
    try:
        with pytest.raises(SourceCredentialError, match="CREDENTIAL_STORAGE_UNAVAILABLE"):
            service.revoke(principals[0], sources[0], issued.credential_id)
    finally:
        sa_event.remove(sessions, "before_commit", fail_commit)
    assert stored(engine, issued.credential_id).revoked_at is None
    service.verify(issued.secret)


def test_digest_uniqueness_failure_preserves_existing_credential_and_redacts_secret(
    credentials, monkeypatch, caplog
) -> None:
    engine, _, service, principals, _, _ = credentials
    generated = generate_token()
    monkeypatch.setattr("app.modules.sources.service.generate_token", lambda: generated)
    first = issue(credentials)
    with caplog.at_level(logging.INFO, logger="sqlalchemy.engine"):
        with pytest.raises(SourceCredentialError) as error:
            issue(credentials)
    assert error.value.code == "CREDENTIAL_STORAGE_UNAVAILABLE"
    assert credential_count(engine, principals[0]) == 1
    assert service.verify(first.secret).credential_id == first.credential_id
    assert first.secret not in caplog.text + "".join(traceback.format_exception(error.value))


def test_revocation_cannot_retarget_another_source_in_the_same_tenant(credentials) -> None:
    engine, _, service, principals, _, _ = credentials
    issued = issue(credentials)
    sibling = uuid4()
    with engine.begin() as connection:
        connection.execute(
            SecuritySource.__table__.insert().values(
                id=sibling,
                organization_id=principals[0].organization_id,
                name="sibling",
                source_type="agent",
                status="active",
            )
        )
    with pytest.raises(SourceCredentialError, match="SOURCE_CREDENTIAL_INVALID"):
        service.revoke(principals[0], sibling, issued.credential_id)
    assert stored(engine, issued.credential_id).revoked_at is None


@pytest.mark.parametrize("ineligible", ["expired", "revoked"])
def test_reactivation_cannot_restore_ineligible_credentials(credentials, ineligible) -> None:
    engine, _, service, principals, sources, clock = credentials
    issued = service.issue(
        principals[0],
        sources[0],
        scopes=[EVENTS_INGEST],
        expires_at=clock[0] + timedelta(seconds=1),
    )
    if ineligible == "revoked":
        service.revoke(principals[0], sources[0], issued.credential_id)
    with engine.begin() as connection:
        connection.execute(
            Organization.__table__.update()
            .where(Organization.id == principals[0].organization_id)
            .values(status="suspended")
        )
    if ineligible == "expired":
        clock[0] += timedelta(seconds=1)
    with engine.begin() as connection:
        connection.execute(
            Organization.__table__.update()
            .where(Organization.id == principals[0].organization_id)
            .values(status="active")
        )
    with pytest.raises(SourceCredentialError, match="SOURCE_CREDENTIAL_INVALID"):
        service.verify(issued.secret)
