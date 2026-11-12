"""Real PostgreSQL incident tests; alert/policy doubles are never production wiring."""

import base64
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import sessionmaker

from app.api.v1.routes import incidents as routes
from app.db.models import Incident, IncidentActivity, IncidentAlert, Membership, Organization, User
from app.main import create_app
from app.modules.incidents.contracts import (
    AlertReference,
    IncidentError,
    IncidentPrincipal,
    VerifiedHumanIdentity,
)
from app.modules.incidents.service import IncidentService

pytestmark = pytest.mark.postgres


class TestOnlyAlerts:
    __test__ = False

    def __init__(self, references):
        self.references = {r.alert_id: r for r in references}

    def require_alerts(self, session, organization_id, alert_ids):
        assert session.in_transaction()
        if any(
            i not in self.references or self.references[i].organization_id != organization_id
            for i in alert_ids
        ):
            raise IncidentError("ALERT_NOT_FOUND")
        return tuple(self.references[i] for i in alert_ids)


@pytest.fixture
def incidents(domain_engine):
    orgs = [uuid4(), uuid4()]
    actors = [uuid4(), uuid4(), uuid4()]
    with domain_engine.begin() as c:
        for org in orgs:
            c.execute(
                Organization.__table__.insert().values(
                    id=org, name="Incident acceptance", slug=f"incident-{org.hex}", status="active"
                )
            )
        for actor, org in zip(actors, [orgs[0], orgs[0], orgs[1]], strict=True):
            c.execute(
                User.__table__.insert().values(
                    id=actor,
                    oidc_issuer="https://identity.example",
                    oidc_subject=actor.hex,
                    status="active",
                )
            )
            c.execute(
                Membership.__table__.insert().values(
                    organization_id=org, user_id=actor, role="analyst", status="active"
                )
            )
    principals = [
        IncidentPrincipal(
            orgs[0], actors[0], "analyst", frozenset({"incidents:read", "incidents:write"})
        ),
        IncidentPrincipal(
            orgs[1], actors[2], "analyst", frozenset({"incidents:read", "incidents:write"})
        ),
    ]
    alerts = TestOnlyAlerts(
        [
            AlertReference(orgs[0], uuid4(), "high"),
            AlertReference(orgs[0], uuid4(), "critical"),
            AlertReference(orgs[1], uuid4(), "low"),
        ]
    )
    sessions = sessionmaker(bind=domain_engine, expire_on_commit=False, autoflush=False)

    @event.listens_for(sessions, "after_begin")
    def bounded_transaction(session, transaction, connection):
        connection.exec_driver_sql("SET LOCAL statement_timeout = '10s'")

    service = IncidentService(sessions, alerts)
    try:
        yield domain_engine, sessions, service, principals, actors, alerts
    finally:
        with domain_engine.begin() as c:
            for model in (IncidentActivity, IncidentAlert, Incident, Membership):
                c.execute(model.__table__.delete().where(model.organization_id.in_(orgs)))
            c.execute(User.__table__.delete().where(User.id.in_(actors)))
            c.execute(Organization.__table__.delete().where(Organization.id.in_(orgs)))


def create(fixture, **kwargs):
    _, _, service, principals, _, alerts = fixture
    alert = next(
        i
        for i, r in alerts.references.items()
        if r.organization_id == principals[0].organization_id
    )
    return service.create(principals[0], title="Investigate", alert_ids=(alert,), **kwargs)


def failure(code, fn):
    with pytest.raises(IncidentError) as e:
        fn()
    assert e.value.code == code


def test_create_and_complete_lifecycle_with_append_only_history(incidents):
    _, _, service, ps, actors, _ = incidents
    row = create(incidents)
    identity = UUID(row["id"])
    assert row["status"] == "open" and row["severity"] == "high" and row["version"] == 1
    actions = [
        ("assigned", actors[1]),
        ("acknowledged", None),
        ("note_added", "Observed facts only"),
        ("status_changed", "resolved"),
        ("status_changed", "closed"),
        ("status_changed", "open"),
    ]
    for action, value in actions:
        row = service.change(
            ps[0], identity, expected_version=row["version"], action=action, value=value
        )
    assert row["resolved_at"] is None and row["version"] == 7
    history = service.history(ps[0], identity)
    assert [r["version"] for r in history["items"]] == list(range(1, 8))
    assert all(
        r["actor_user_id"] == str(ps[0].user_id) and r["created_at"].endswith("Z")
        for r in history["items"]
    )
    assert service.get(ps[0], identity) == row


@pytest.mark.parametrize(
    "action,value",
    [
        ("status_changed", "closed"),
        ("status_changed", "open"),
        ("status_changed", "bogus"),
        ("note_added", " "),
    ],
)
def test_invalid_changes_do_not_increment_version_or_history(incidents, action, value):
    _, _, service, ps, _, _ = incidents
    row = create(incidents)
    code = "INCIDENT_INVALID" if action == "note_added" else "INCIDENT_TRANSITION_INVALID"
    failure(
        code,
        lambda: service.change(
            ps[0], UUID(row["id"]), expected_version=1, action=action, value=value
        ),
    )
    assert service.get(ps[0], UUID(row["id"]))["version"] == 1
    assert len(service.history(ps[0], UUID(row["id"]))["items"]) == 1


def test_cross_tenant_access_assignment_and_alerts(incidents):
    _, _, service, ps, actors, alerts = incidents
    row = create(incidents)
    identity = UUID(row["id"])
    failure("INCIDENT_NOT_FOUND", lambda: service.get(ps[1], identity))
    failure("INCIDENT_NOT_FOUND", lambda: service.history(ps[1], identity))
    failure(
        "INCIDENT_NOT_FOUND",
        lambda: service.change(ps[1], identity, expected_version=1, action="acknowledged"),
    )
    failure(
        "INCIDENT_ASSIGNEE_INVALID",
        lambda: service.change(
            ps[0], identity, expected_version=1, action="assigned", value=actors[2]
        ),
    )
    foreign_alert = next(
        i for i, r in alerts.references.items() if r.organization_id == ps[1].organization_id
    )
    failure(
        "ALERT_NOT_FOUND",
        lambda: service.change(
            ps[0], identity, expected_version=1, action="alert_linked", value=foreign_alert
        ),
    )
    failure("ALERT_NOT_FOUND", lambda: service.create(ps[0], title="Denied", alert_ids=(uuid4(),)))
    assert service.list(ps[1])["items"] == []


def test_links_are_verified_and_duplicate_links_rejected(incidents):
    _, _, service, ps, _, alerts = incidents
    row = create(incidents)
    alert = next(i for i, r in alerts.references.items() if r.severity == "critical")
    linked = service.change(
        ps[0], UUID(row["id"]), expected_version=1, action="alert_linked", value=alert
    )
    assert linked["severity"] == "critical" and len(linked["alert_ids"]) == 2
    failure(
        "INCIDENT_ALERT_ALREADY_LINKED",
        lambda: service.change(
            ps[0], UUID(row["id"]), expected_version=2, action="alert_linked", value=alert
        ),
    )


@pytest.mark.parametrize(
    "entity,state",
    [
        ("membership", "suspended"),
        ("membership", "invited"),
        ("user", "disabled"),
        ("organization", "suspended"),
        ("role", "viewer"),
    ],
)
def test_membership_state_and_role_binding_are_rechecked(incidents, entity, state):
    engine, _, service, ps, _, _ = incidents
    row = create(incidents)
    with engine.begin() as c:
        if entity in {"membership", "role"}:
            c.execute(
                Membership.__table__.update()
                .where(
                    Membership.organization_id == ps[0].organization_id,
                    Membership.user_id == ps[0].user_id,
                )
                .values(**{"role" if entity == "role" else "status": state})
            )
        elif entity == "user":
            c.execute(User.__table__.update().where(User.id == ps[0].user_id).values(status=state))
        else:
            c.execute(
                Organization.__table__.update()
                .where(Organization.id == ps[0].organization_id)
                .values(status=state)
            )
    failure("INCIDENT_FORBIDDEN", lambda: service.get(ps[0], UUID(row["id"])))


def test_permissions_are_explicit_and_not_inferred_from_roles(incidents):
    _, _, service, ps, _, _ = incidents
    row = create(incidents)
    read_only = replace(ps[0], permissions=frozenset({"incidents:read"}))
    assert service.get(read_only, UUID(row["id"]))["id"] == row["id"]
    failure(
        "INCIDENT_FORBIDDEN",
        lambda: service.change(
            read_only, UUID(row["id"]), expected_version=1, action="acknowledged"
        ),
    )
    failure(
        "INCIDENT_FORBIDDEN",
        lambda: service.get(replace(ps[0], permissions=frozenset()), UUID(row["id"])),
    )
    failure("INCIDENT_FORBIDDEN", lambda: service.get(ps[0].user_id, UUID(row["id"])))


def test_concurrent_changes_have_one_winner_and_consistent_activity(incidents):
    _, _, service, ps, _, _ = incidents
    row = create(incidents)
    barrier = Barrier(2)

    def change():
        barrier.wait(timeout=10)
        try:
            return service.change(
                ps[0], UUID(row["id"]), expected_version=1, action="acknowledged"
            )["version"]
        except IncidentError as e:
            return e.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: change(), range(2)))
    assert sorted(map(str, results)) == ["2", "INCIDENT_VERSION_CONFLICT"]
    assert len(service.history(ps[0], UUID(row["id"]))["items"]) == 2


def test_commit_failure_rolls_back_incident_and_audit(incidents):
    engine, sessions, service, ps, _, _ = incidents
    row = create(incidents)

    def fail_commit(session):
        raise OperationalError("sensitive SQL", {}, Exception("secret-value"))

    event.listen(sessions, "before_commit", fail_commit)
    try:
        failure(
            "INCIDENT_UNAVAILABLE",
            lambda: service.change(
                ps[0],
                UUID(row["id"]),
                expected_version=1,
                action="note_added",
                value="private-note",
            ),
        )
    finally:
        event.remove(sessions, "before_commit", fail_commit)
    with engine.connect() as c:
        assert c.scalar(select(Incident.version).where(Incident.id == UUID(row["id"]))) == 1
        assert (
            c.scalar(
                select(func.count())
                .select_from(IncidentActivity)
                .where(IncidentActivity.incident_id == UUID(row["id"]))
            )
            == 1
        )


def test_reference_and_assignee_database_constraints(incidents):
    engine, _, _, ps, actors, _ = incidents
    row = create(incidents)
    for model, values in [
        (Incident, {"assigned_to_user_id": actors[2]}),
        (
            IncidentAlert,
            {
                "organization_id": ps[1].organization_id,
                "incident_id": UUID(row["id"]),
                "alert_id": uuid4(),
            },
        ),
        (
            IncidentActivity,
            {
                "organization_id": ps[0].organization_id,
                "incident_id": UUID(row["id"]),
                "actor_user_id": actors[2],
                "version": 2,
                "action": "note_added",
                "details": {},
            },
        ),
    ]:
        with pytest.raises(IntegrityError), engine.begin() as c:
            if model is Incident:
                c.execute(
                    model.__table__.update().where(model.id == UUID(row["id"])).values(**values)
                )
            else:
                c.execute(model.__table__.insert().values(**values))


def test_pagination_is_tenant_scoped_and_bounded(incidents):
    _, _, service, ps, _, _ = incidents
    first = create(incidents)
    second = create(incidents)
    page = service.list(ps[0], limit=1)
    assert page["items"][0]["id"] == first["id"] and page["next_cursor"]
    assert (
        service.list(ps[0], limit=1, cursor=page["next_cursor"])["items"][0]["id"] == second["id"]
    )
    failure("INCIDENT_INVALID", lambda: service.list(ps[0], cursor="invalid"))
    numeric_cursor = base64.urlsafe_b64encode(json.dumps([123, 456]).encode()).decode()
    failure("INCIDENT_INVALID", lambda: service.list(ps[0], cursor=numeric_cursor))
    failure("INCIDENT_INVALID", lambda: service.list(ps[0], limit=101))


def test_no_alert_adapter_denies_creation_without_partial_rows(incidents):
    engine, sessions, _, ps, _, _ = incidents
    service = IncidentService(sessions)
    failure(
        "ALERT_INTEGRATION_UNAVAILABLE",
        lambda: service.create(ps[0], title="Unavailable", alert_ids=(uuid4(),)),
    )
    with engine.connect() as c:
        assert (
            c.scalar(
                select(func.count())
                .select_from(Incident)
                .where(Incident.organization_id == ps[0].organization_id)
            )
            == 0
        )


@pytest.fixture
def http_incidents(incidents):
    _, _, service, ps, _, _ = incidents
    app = create_app()

    class ExplicitTestPolicy:
        def authorize(self, identity):
            assert identity.user_id == ps[0].user_id
            return ps[0]

    app.dependency_overrides[routes.verified_human_identity] = lambda: VerifiedHumanIdentity(
        ps[0].user_id
    )
    app.dependency_overrides[routes.incident_authorization_provider] = lambda: ExplicitTestPolicy()
    app.dependency_overrides[routes.incident_service] = lambda: service
    with TestClient(app) as client:
        yield app, client


def test_http_endpoints_and_safe_validation(incidents, http_incidents):
    _, client = http_incidents
    _, _, _, ps, actors, alerts = incidents
    alert = next(
        i for i, r in alerts.references.items() if r.organization_id == ps[0].organization_id
    )
    response = client.post(
        "/api/v1/incidents", json={"title": "HTTP incident", "alert_ids": [str(alert)]}
    )
    assert response.status_code == 201
    row = response.json()
    path = "/api/v1/incidents/" + row["id"]
    for route, method, body in [
        ("/assignment", "put", {"assigned_to_user_id": str(actors[1])}),
        ("/acknowledge", "post", {}),
        ("/notes", "post", {"note": "Analyst observation"}),
        ("/status", "put", {"status": "resolved"}),
        ("/status", "put", {"status": "closed"}),
    ]:
        response = getattr(client, method)(
            path + route, json={"expected_version": row["version"], **body}
        )
        assert response.status_code == 200, response.text
        row = response.json()
    assert client.get(path).json() == row
    assert len(client.get(path + "/activities").json()["items"]) == 6
    assert client.get("/api/v1/incidents").json()["items"][0]["id"] == row["id"]
    invalid = client.post(path + "/notes", json={"expected_version": True, "note": "DO-NOT-ECHO"})
    assert invalid.status_code == 422 and "DO-NOT-ECHO" not in invalid.text
    assert invalid.json()["request_id"] == invalid.headers["x-request-id"]
    conflict = client.post(path + "/acknowledge", json={"expected_version": 1})
    assert conflict.status_code == 409 and conflict.json()["code"] == "INCIDENT_VERSION_CONFLICT"


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer snt_v1_" + "A" * 43},
        {"X-User-ID": str(uuid4()), "X-Organization-ID": str(uuid4()), "X-Authorized": "true"},
    ],
)
def test_unconfigured_identity_denies_even_with_source_secret_or_claimed_identity(headers):
    with TestClient(create_app()) as client:
        r = client.get("/api/v1/incidents", headers=headers)
    assert r.status_code == 503 and r.json()["code"] == "HUMAN_IDENTITY_UNAVAILABLE"


def test_authenticated_identity_without_authorization_provider_is_denied():
    app = create_app()
    app.dependency_overrides[routes.verified_human_identity] = lambda: VerifiedHumanIdentity(
        uuid4()
    )
    with TestClient(app) as client:
        r = client.get("/api/v1/incidents")
    assert r.status_code == 503 and r.json()["code"] == "HUMAN_AUTHORIZATION_UNAVAILABLE"


def test_unavailable_or_invalid_authorization_provider_denies(http_incidents):
    app, client = http_incidents

    class Unavailable:
        def authorize(self, identity):
            raise IncidentError("HUMAN_AUTHORIZATION_UNAVAILABLE")

    class Invalid:
        def authorize(self, identity):
            return True

    for provider, status in [(Unavailable(), 503), (Invalid(), 403)]:
        app.dependency_overrides[routes.incident_authorization_provider] = lambda p=provider: p
        assert client.get("/api/v1/incidents").status_code == status
