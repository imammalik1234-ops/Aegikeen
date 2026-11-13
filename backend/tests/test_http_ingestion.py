import asyncio
import http.client
import json
import logging
import os
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from ingestion_helpers import body, event
from sqlalchemy import event as sa_event
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from app.api import dependencies
from app.api.dependencies import (
    get_credential_service,
    get_ingestion_limits,
    get_ingestion_service,
)
from app.api.errors import UpstreamRateLimited
from app.api.schemas import BatchResponse, ProblemResponse
from app.core.config import settings
from app.db.models import (
    IngestionBatch,
    Membership,
    Organization,
    OutboxJob,
    SecurityEvent,
    SecuritySource,
    SourceCredential,
    User,
)
from app.main import create_app
from app.modules.identity.principals import AuthorizedSourceManagementPrincipal
from app.modules.ingestion.errors import IngestionError
from app.modules.ingestion.service import IngestionService
from app.modules.ingestion.validation import (
    DEFAULT_LIMITS,
    EVENT_TYPES,
    IngestionLimits,
    canonical_json,
)
from app.modules.sources.errors import SourceCredentialError
from app.modules.sources.service import SourceCredentialService, VerifiedSourceCredential
from app.modules.sources.tokens import generate_token
from app.modules.sources.values import EVENTS_INGEST

pytestmark = pytest.mark.postgres
ENDPOINT = "/api/v1/events/batch"
CONTRACTS = Path(__file__).resolve().parents[2] / "docs/contracts"


@pytest.fixture
def http_ingestion(domain_engine):
    orgs, sources, actors = [uuid4(), uuid4()], [uuid4(), uuid4()], [uuid4(), uuid4()]
    with domain_engine.begin() as connection:
        for org, source, actor in zip(orgs, sources, actors, strict=True):
            connection.execute(
                Organization.__table__.insert().values(
                    id=org, name="HTTP test", slug=f"http-{org.hex}", status="active"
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
    sessions = sessionmaker(bind=domain_engine, autoflush=False, expire_on_commit=False)
    clock = [datetime(2026, 11, 12, 8, tzinfo=UTC)]
    credentials = SourceCredentialService(sessions, clock=lambda: clock[0])
    principals = [
        AuthorizedSourceManagementPrincipal(org, actor)
        for org, actor in zip(orgs, actors, strict=True)
    ]
    issued = [
        credentials.issue(principal, source, scopes=[EVENTS_INGEST], expires_at=None)
        for principal, source in zip(principals, sources, strict=True)
    ]
    ingestion = IngestionService(sessions, max_attempts=settings.outbox_max_attempts)
    application = create_app()
    application.dependency_overrides[get_credential_service] = lambda: credentials
    application.dependency_overrides[get_ingestion_service] = lambda: ingestion
    with TestClient(application) as client:
        env = SimpleNamespace(
            engine=domain_engine,
            sessions=sessions,
            credentials=credentials,
            ingestion=ingestion,
            orgs=orgs,
            sources=sources,
            principals=principals,
            clock=clock,
            issued=issued,
            app=application,
            client=client,
        )
        try:
            yield env
        finally:
            application.dependency_overrides.clear()
            with domain_engine.begin() as connection:
                for model in (
                    OutboxJob,
                    SecurityEvent,
                    IngestionBatch,
                    SourceCredential,
                    SecuritySource,
                    Membership,
                ):
                    connection.execute(
                        model.__table__.delete().where(model.organization_id.in_(orgs))
                    )
                connection.execute(User.__table__.delete().where(User.id.in_(actors)))
                connection.execute(Organization.__table__.delete().where(Organization.id.in_(orgs)))


def headers(env, *, key="http-key", tenant=0):
    return {
        "Authorization": f"Bearer {env.issued[tenant].secret}",
        "Content-Type": "application/json",
        "Idempotency-Key": key,
    }


def post(env, *events, key="http-key", tenant=0):
    return env.client.post(
        ENDPOINT,
        content=body(*(events or (event(),))),
        headers=headers(env, key=key, tenant=tenant),
    )


def counts(env):
    with env.engine.connect() as connection:
        return tuple(
            connection.scalar(
                select(func.count()).select_from(model).where(model.organization_id.in_(env.orgs))
            )
            for model in (IngestionBatch, SecurityEvent, OutboxJob)
        )


def assert_problem(response, status, code):
    assert response.status_code == status, response.text
    data = response.json()
    ProblemResponse.model_validate_json(response.content)
    contract = json.loads((CONTRACTS / "problem-v1.schema.json").read_text())
    assert set(contract["required"]) <= set(data) <= set(contract["properties"])
    assert data["code"] == code and data["status"] == status
    assert str(UUID(data["request_id"])) == response.headers["X-Request-ID"]
    assert response.headers["content-type"] == "application/json"
    for issue in data.get("errors", []):
        schema = contract["properties"]["errors"]["items"]
        assert set(schema["required"]) <= set(issue) <= set(schema["properties"])
        assert "index" not in issue or type(issue["index"]) is int
    return data


def assert_success(response, status):
    assert response.status_code == status, response.text
    data = response.json()
    BatchResponse.model_validate_json(response.content)
    contract = json.loads((CONTRACTS / "event-batch-response-v1.schema.json").read_text())
    assert set(data) == set(contract["required"]) == set(contract["properties"])
    assert data["status"] in contract["properties"]["status"]["enum"]
    for outcome in data["events"]:
        schema = contract["properties"]["events"]["items"]
        assert set(outcome) == set(schema["required"]) == set(schema["properties"])
    assert (
        data["received_count"]
        == data["accepted_count"] + data["duplicate_count"]
        == len(data["events"])
    )
    assert UUID(response.headers["X-Request-ID"]).version == 4
    assert response.headers["content-type"] == "application/json"
    return data


def test_valid_credential_batch_and_outbox_commit(http_ingestion):
    env = http_ingestion
    data = assert_success(post(env), 202)
    assert data["accepted_count"] == 1 and counts(env) == (1, 1, 1)
    with env.engine.connect() as connection:
        stored_event = connection.execute(
            select(SecurityEvent.__table__).where(
                SecurityEvent.id == UUID(data["events"][0]["event_id"])
            )
        ).one()
        job = connection.execute(
            select(OutboxJob.__table__).where(
                OutboxJob.ingestion_batch_id == UUID(data["batch_id"])
            )
        ).one()
    assert stored_event.organization_id == env.orgs[0] and stored_event.source_id == env.sources[0]
    assert job.organization_id == env.orgs[0] and job.dedupe_key == data["batch_id"]
    assert job.max_attempts == settings.outbox_max_attempts
    assert "Idempotent-Replay" not in post(env, key="another").headers


def test_exact_replay_and_duplicates(http_ingestion):
    env = http_ingestion
    original = post(env)
    replay = post(env)
    assert assert_success(replay, 202) == assert_success(original, 202)
    assert replay.headers["Idempotent-Replay"] == "true"
    assert replay.headers["X-Request-ID"] != original.headers["X-Request-ID"]
    assert counts(env) == (1, 1, 1)
    duplicate = post(env, key="duplicate")
    duplicate_data = assert_success(duplicate, 200)
    assert duplicate_data["duplicate_count"] == 1 and duplicate_data["accepted_count"] == 0
    assert duplicate_data["events"][0]["event_id"] == original.json()["events"][0]["event_id"]
    replay_duplicate = post(env, key="duplicate")
    assert assert_success(replay_duplicate, 200) == duplicate_data
    assert replay_duplicate.headers["Idempotent-Replay"] == "true"
    assert counts(env) == (2, 1, 1)


@pytest.mark.parametrize(
    "key,code", [("http-key", "IDEMPOTENCY_KEY_REUSED"), ("new-key", "EVENT_ID_CONFLICT")]
)
def test_changed_content_conflicts_and_rolls_back(http_ingestion, key, code):
    env = http_ingestion
    assert_success(post(env, event("z")), 202)
    response = post(env, event("a-new"), event("z", payload={"changed": True}), key=key)
    assert_problem(response, 409, code)
    assert counts(env) == (1, 1, 1)


def test_concurrent_http_retries_share_one_committed_batch(http_ingestion):
    env = http_ingestion
    barrier = Barrier(2)

    def request():
        barrier.wait(timeout=10)
        return post(env)

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: request(), range(2)))
    assert assert_success(responses[0], 202) == assert_success(responses[1], 202)
    assert sum(response.headers.get("Idempotent-Replay") == "true" for response in responses) == 1
    assert counts(env) == (1, 1, 1)


def test_mixed_duplicate_and_new_events(http_ingestion):
    env = http_ingestion
    post(env)
    data = assert_success(post(env, event(), event("new"), key="mixed"), 202)
    assert (data["accepted_count"], data["duplicate_count"]) == (1, 1)
    assert counts(env) == (2, 2, 2)


@pytest.mark.parametrize(
    "authorization",
    [None, "", "Basic token", "Bearer", "Bearer wrong", "Bearer " + generate_token().secret],
)
def test_invalid_credentials(http_ingestion, authorization):
    env = http_ingestion
    request_headers = headers(env)
    request_headers.pop("Authorization")
    if authorization is not None:
        request_headers["Authorization"] = authorization
    response = env.client.post(ENDPOINT, content=body(event()), headers=request_headers)
    assert_problem(response, 401, "SOURCE_CREDENTIAL_INVALID")
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert counts(env) == (0, 0, 0)


@pytest.mark.parametrize(
    "state,status,code",
    [
        ("revoked", 401, "SOURCE_CREDENTIAL_INVALID"),
        ("expired", 401, "SOURCE_CREDENTIAL_INVALID"),
        ("disabled", 403, "SOURCE_INGESTION_FORBIDDEN"),
        ("suspended", 403, "SOURCE_INGESTION_FORBIDDEN"),
        ("scope", 403, "SOURCE_INGESTION_FORBIDDEN"),
    ],
)
def test_inactive_credentials_source_org_and_scope(http_ingestion, state, status, code):
    env = http_ingestion
    if state == "revoked":
        env.credentials.revoke(env.principals[0], env.sources[0], env.issued[0].credential_id)
    else:
        with env.engine.begin() as connection:
            if state == "expired":
                connection.execute(
                    SourceCredential.__table__.update()
                    .where(SourceCredential.id == env.issued[0].credential_id)
                    .values(expires_at=env.clock[0] + timedelta(seconds=1))
                )
                env.clock[0] += timedelta(seconds=1)
            elif state == "scope":
                connection.execute(
                    SourceCredential.__table__.update()
                    .where(SourceCredential.id == env.issued[0].credential_id)
                    .values(scopes=["unknown"])
                )
            elif state == "disabled":
                connection.execute(
                    SecuritySource.__table__.update()
                    .where(SecuritySource.id == env.sources[0])
                    .values(status="disabled")
                )
            else:
                connection.execute(
                    Organization.__table__.update()
                    .where(Organization.id == env.orgs[0])
                    .values(status="suspended")
                )
    assert_problem(post(env), status, code)
    assert counts(env) == (0, 0, 0)


def test_http_dependency_requires_ingestion_scope(http_ingestion):
    env = http_ingestion
    verifier = Mock()
    verifier.verify.return_value = VerifiedSourceCredential(
        env.orgs[0], env.sources[0], env.issued[0].credential_id, frozenset()
    )
    env.app.dependency_overrides[get_credential_service] = lambda: verifier
    assert_problem(post(env), 403, "SOURCE_INGESTION_FORBIDDEN")
    assert counts(env) == (0, 0, 0)


@pytest.mark.parametrize(
    "field", ["organization_id", "source_id", "credential_id", "received_at", "severity"]
)
@pytest.mark.parametrize("location", ["batch", "event"])
def test_body_cannot_override_identity_or_server_fields(http_ingestion, field, location):
    env = http_ingestion
    payload = {"events": [event()]}
    target = payload if location == "batch" else payload["events"][0]
    target[field] = str(env.orgs[1])
    response = env.client.post(ENDPOINT, content=json.dumps(payload), headers=headers(env))
    assert_problem(response, 422, "EVENT_BATCH_INVALID")
    assert counts(env) == (0, 0, 0)


def test_headers_and_payload_metadata_do_not_choose_tenant(http_ingestion):
    env = http_ingestion
    request_headers = {
        **headers(env),
        "X-Organization-ID": str(env.orgs[1]),
        "X-Source-ID": str(env.sources[1]),
        "X-Request-ID": str(uuid4()),
    }
    response = env.client.post(
        ENDPOINT,
        content=body(
            event(payload={"organization_id": str(env.orgs[1]), "source_id": str(env.sources[1])})
        ),
        headers=request_headers,
    )
    data = assert_success(response, 202)
    assert response.headers["X-Request-ID"] != request_headers["X-Request-ID"]
    with env.engine.connect() as connection:
        stored = connection.execute(
            select(SecurityEvent.__table__).where(
                SecurityEvent.id == UUID(data["events"][0]["event_id"])
            )
        ).one()
    assert stored.organization_id == env.orgs[0] and stored.source_id == env.sources[0]
    assert stored.raw_payload["payload"]["organization_id"] == str(env.orgs[1])


def test_http_idempotency_is_tenant_source_scoped(http_ingestion):
    env = http_ingestion
    first, other = post(env), post(env, tenant=1)
    assert_success(first, 202)
    assert_success(other, 202)
    assert first.json()["batch_id"] != other.json()["batch_id"]
    assert counts(env) == (2, 2, 2)


@pytest.mark.parametrize("wire", [b"", b"{", b"not json", b"\xff", b'{"events":[NaN]}'])
def test_malformed_json(http_ingestion, wire):
    env = http_ingestion
    response = env.client.post(ENDPOINT, content=wire, headers=headers(env))
    assert_problem(response, 400, "MALFORMED_JSON")
    assert counts(env) == (0, 0, 0)


@pytest.mark.parametrize(
    "payload",
    [
        None,
        [],
        {},
        {"events": []},
        {"events": {}},
        {"events": [None]},
        {"events": [event(), event()]},
    ],
)
def test_malformed_batch_envelopes(http_ingestion, payload):
    env = http_ingestion
    response = env.client.post(ENDPOINT, content=json.dumps(payload), headers=headers(env))
    assert_problem(response, 422, "EVENT_BATCH_INVALID")
    assert counts(env) == (0, 0, 0)


@pytest.mark.parametrize(
    "changes",
    [
        {"event_class": "unsupported"},
        {"event_type": "process.unknown"},
        {"unknown": "sensitive"},
        {"occurred_at": "2026-11-12T08:30:00"},
        {"occurred_at": None},
        {"payload": []},
    ],
)
def test_invalid_event_rejects_entire_batch(http_ingestion, changes):
    env = http_ingestion
    data = assert_problem(
        post(env, event("valid"), event("invalid", **changes)), 422, "EVENT_BATCH_INVALID"
    )
    assert data["errors"][0]["index"] == 1
    assert counts(env) == (0, 0, 0)


def test_missing_timestamp_rejects_entire_batch(http_ingestion):
    env = http_ingestion
    invalid = event("invalid")
    invalid.pop("occurred_at")
    assert_problem(post(env, event("valid"), invalid), 422, "EVENT_BATCH_INVALID")
    assert counts(env) == (0, 0, 0)


@pytest.mark.parametrize("key", [None, "", "has space", "k" * 129])
def test_required_idempotency_key_uses_application_validation(http_ingestion, key):
    env = http_ingestion
    request_headers = headers(env)
    request_headers.pop("Idempotency-Key")
    if key is not None:
        request_headers["Idempotency-Key"] = key
    data = assert_problem(
        env.client.post(ENDPOINT, content=body(event()), headers=request_headers),
        422,
        "EVENT_BATCH_INVALID",
    )
    assert data["errors"][0]["path"] == "Idempotency-Key"
    assert "index" not in data["errors"][0]
    assert counts(env) == (0, 0, 0)


@pytest.mark.parametrize(
    "media_type", [None, "text/plain", "application/problem+json", "application/json-invalid"]
)
def test_missing_or_unsupported_content_type(http_ingestion, media_type):
    env = http_ingestion
    request_headers = headers(env)
    request_headers.pop("Content-Type")
    if media_type is not None:
        request_headers["Content-Type"] = media_type
    response = env.client.post(ENDPOINT, content=body(event()), headers=request_headers)
    assert_problem(response, 415, "UNSUPPORTED_MEDIA_TYPE")
    assert counts(env) == (0, 0, 0)


def test_json_content_type_with_utf8_parameter(http_ingestion):
    env = http_ingestion
    request_headers = {**headers(env), "Content-Type": "application/json; charset=utf-8"}
    assert_success(env.client.post(ENDPOINT, content=body(event()), headers=request_headers), 202)


@pytest.mark.parametrize("extra", [0, 1])
def test_one_mib_body_boundary_with_content_length(http_ingestion, extra):
    env = http_ingestion
    wire = body(event())
    wire += b" " * (DEFAULT_LIMITS.max_body_bytes - len(wire) + extra)
    response = env.client.post(ENDPOINT, content=wire, headers=headers(env))
    if extra:
        assert_problem(response, 413, "REQUEST_TOO_LARGE")
        assert counts(env) == (0, 0, 0)
    else:
        assert_success(response, 202)
        assert counts(env) == (1, 1, 1)


@pytest.mark.parametrize("count", [100, 101])
def test_event_count_boundary(http_ingestion, count):
    env = http_ingestion
    response = post(env, *(event(f"event-{index}") for index in range(count)))
    if count == 100:
        assert_success(response, 202)
        assert counts(env) == (1, 100, 1)
    else:
        assert_problem(response, 413, "REQUEST_TOO_LARGE")
        assert counts(env) == (0, 0, 0)


@pytest.mark.parametrize("extra", [0, 1])
def test_serialized_event_size_boundary(http_ingestion, extra):
    env = http_ingestion
    item = event(payload={"data": ""})
    item["payload"]["data"] = "x" * (
        DEFAULT_LIMITS.max_event_bytes - len(canonical_json(item)) + extra
    )
    response = post(env, item)
    if extra:
        assert_problem(response, 413, "REQUEST_TOO_LARGE")
        assert counts(env) == (0, 0, 0)
    else:
        assert_success(response, 202)


@pytest.mark.parametrize("stage", ["outbox", "commit"])
def test_database_failure_is_503_and_atomic(http_ingestion, stage, caplog):
    env = http_ingestion

    def fail_outbox(connection, cursor, statement, parameters, context, executemany):
        if statement.startswith("INSERT INTO outbox_jobs"):
            connection.exec_driver_sql("SELECT 1 / 0")

    def fail_commit(session):
        session.connection().exec_driver_sql("SELECT 1 / 0")

    target, event_name, handler = (
        (env.engine, "before_cursor_execute", fail_outbox)
        if stage == "outbox"
        else (env.sessions, "before_commit", fail_commit)
    )
    # Auth uses the same factory, so a commit hook would fail verification first.
    if stage == "commit":
        verified = env.credentials.verify(env.issued[0].secret)
        verifier = Mock()
        verifier.verify.return_value = verified
        env.app.dependency_overrides[get_credential_service] = lambda: verifier
    sa_event.listen(target, event_name, handler)
    try:
        with caplog.at_level(logging.INFO):
            response = post(env, event(payload={"private": "sensitive-test-payload"}))
    finally:
        sa_event.remove(target, event_name, handler)
    assert_problem(response, 503, "INGESTION_UNAVAILABLE")
    assert counts(env) == (0, 0, 0)
    public = response.text + caplog.text
    assert env.issued[0].secret not in public
    assert "sensitive-test-payload" not in public and "division by zero" not in public


@pytest.mark.parametrize(
    "service_name,error,status,code",
    [
        (
            "credential",
            SourceCredentialError("CREDENTIAL_STORAGE_UNAVAILABLE"),
            503,
            "INGESTION_UNAVAILABLE",
        ),
        ("ingestion", IngestionError("INGESTION_UNAVAILABLE"), 503, "INGESTION_UNAVAILABLE"),
        ("ingestion", IngestionError("UNKNOWN_INTERNAL_CODE"), 500, "INTERNAL_ERROR"),
        ("ingestion", IngestionError("RATE_LIMITED"), 500, "INTERNAL_ERROR"),
        ("ingestion", UpstreamRateLimited(17), 429, "RATE_LIMITED"),
    ],
)
def test_specific_failure_mappings(http_ingestion, service_name, error, status, code):
    env = http_ingestion
    service = Mock()
    if service_name == "credential":
        service.verify.side_effect = error
        dependency = get_credential_service
    else:
        service.ingest.side_effect = error
        dependency = get_ingestion_service
    env.app.dependency_overrides[dependency] = lambda: service
    response = post(env)
    assert_problem(response, status, code)
    if status == 429:
        assert response.headers["Retry-After"] == "17"
    else:
        assert "Retry-After" not in response.headers
    assert counts(env) == (0, 0, 0)


@pytest.mark.parametrize("service_name", ["credential", "ingestion"])
def test_internal_errors_and_logs_never_disclose_secrets(http_ingestion, service_name, caplog):
    env = http_ingestion
    secret = env.issued[0].secret
    service = Mock()
    error = RuntimeError(f"SQL secret={secret}; payload=private-payload; SELECT credentials")
    if service_name == "credential":
        service.verify.side_effect = error
        dependency = get_credential_service
    else:
        service.ingest.side_effect = error
        dependency = get_ingestion_service
    env.app.dependency_overrides[dependency] = lambda: service
    with caplog.at_level(logging.DEBUG):
        response = post(env, event(payload={"private": "private-payload"}))
    data = assert_problem(response, 500, "INTERNAL_ERROR")
    assert data["detail"] == "The request could not be completed."
    assert counts(env) == (0, 0, 0)
    for sensitive in (secret, "private-payload", "SELECT credentials", "RuntimeError", "Traceback"):
        assert sensitive not in response.text + caplog.text


def test_validation_errors_do_not_echo_sensitive_data(http_ingestion, caplog):
    env = http_ingestion
    with caplog.at_level(logging.DEBUG):
        response = post(
            env,
            event(
                payload={"secret": env.issued[0].secret}, **{"private-field-name": "private-value"}
            ),
        )
    assert_problem(response, 422, "EVENT_BATCH_INVALID")
    for sensitive in (env.issued[0].secret, "private-field-name", "private-value"):
        assert sensitive not in response.text + caplog.text


def test_openapi_describes_authentication_key_and_responses(http_ingestion):
    schema = http_ingestion.client.get("/openapi.json").json()
    operation = schema["paths"][ENDPOINT]["post"]
    assert operation["security"] == [{"SourceCredential": []}]
    assert schema["components"]["securitySchemes"]["SourceCredential"]["scheme"] == "bearer"
    assert operation["parameters"][0]["name"] == "Idempotency-Key"
    assert operation["parameters"][0]["required"] is True
    assert {
        "200",
        "202",
        "400",
        "401",
        "403",
        "409",
        "413",
        "415",
        "422",
        "429",
        "500",
        "503",
    } <= set(operation["responses"])
    request_schema = operation["requestBody"]["content"]["application/json"]["schema"]
    assert request_schema["required"] == ["events"]
    assert request_schema["additionalProperties"] is False
    events = request_schema["properties"]["events"]
    assert (events["minItems"], events["maxItems"]) == (1, 100)
    variants = events["items"]["oneOf"]
    assert len(variants) == len(EVENT_TYPES)
    for variant in variants:
        required = {
            "schema_version",
            "external_event_id",
            "event_class",
            "event_type",
            "occurred_at",
            "payload",
        }
        assert set(variant["required"]) == required
        assert variant["additionalProperties"] is False
        properties = variant["properties"]
        event_class = properties["event_class"]["const"]
        assert properties["schema_version"] == {"type": "string", "const": "1.0"}
        assert properties["external_event_id"]["minLength"] == 1
        assert properties["external_event_id"]["maxLength"] == 255
        assert set(properties["event_type"]["enum"]) == EVENT_TYPES[event_class]
        assert properties["occurred_at"]["format"] == "date-time"
        assert properties["occurred_at"]["pattern"].endswith("$")
        assert properties["payload"] == {"type": "object"}


async def raw_request(application, request_headers, chunks):
    """Send separate ASGI body frames; TestClient/httpx may coalesce generators."""
    messages = []
    consumed = 0

    async def receive():
        nonlocal consumed
        assert consumed < len(chunks), "Application read past the supplied body"
        chunk = chunks[consumed]
        consumed += 1
        return {"type": "http.request", "body": chunk, "more_body": consumed < len(chunks)}

    async def send(message):
        messages.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": ENDPOINT,
        "raw_path": ENDPOINT.encode(),
        "query_string": b"",
        "root_path": "",
        "server": ("testserver", 80),
        "client": ("127.0.0.1", 1234),
        "headers": [(key.lower().encode(), value.encode()) for key, value in request_headers],
    }
    await application(scope, receive, send)
    start = next(message for message in messages if message["type"] == "http.response.start")
    response_body = b"".join(
        message.get("body", b"") for message in messages if message["type"] == "http.response.body"
    )
    return SimpleNamespace(
        status_code=start["status"],
        content=response_body,
        text=response_body.decode(),
        headers={key.decode().lower(): value.decode() for key, value in start["headers"]},
        json=lambda: json.loads(response_body),
        consumed=consumed,
    )


@pytest.mark.parametrize("declared", [None, "1", "invalid", "0" * 5000, "duplicate"])
def test_oversized_stream_stops_without_trusting_length(http_ingestion, declared):
    env = http_ingestion
    request_headers = list(headers(env).items())
    if declared == "duplicate":
        request_headers.extend([("Content-Length", "1"), ("Content-Length", "1")])
    elif declared is not None:
        request_headers.append(("Content-Length", declared))
    chunks = [b"x" * (256 * 1024)] * 6
    response = asyncio.run(raw_request(env.app, request_headers, chunks))
    # Raw helper uses lowercase header names rather than httpx's case-insensitive map.
    response.headers["X-Request-ID"] = response.headers["x-request-id"]
    assert_problem(response, 413, "REQUEST_TOO_LARGE")
    assert response.consumed == 5  # Stop at the first byte over 1 MiB, leave frame 6 unread.
    assert counts(env) == (0, 0, 0)


def test_exact_one_mib_stream_without_content_length(http_ingestion):
    env = http_ingestion
    wire = body(event())
    wire += b" " * (DEFAULT_LIMITS.max_body_bytes - len(wire))
    chunks = [wire[index : index + 65536] for index in range(0, len(wire), 65536)]
    response = asyncio.run(raw_request(env.app, list(headers(env).items()), chunks))
    response.headers["X-Request-ID"] = response.headers["x-request-id"]
    assert_success(response, 202)
    assert counts(env) == (1, 1, 1)


@pytest.mark.parametrize("length", [str(1024 * 1024 + 1), "9" * 5000])
def test_oversized_declared_length_rejected_before_body_read(http_ingestion, length):
    env = http_ingestion
    request_headers = [*headers(env).items(), ("Content-Length", length)]
    response = asyncio.run(raw_request(env.app, request_headers, [body(event())]))
    response.headers["X-Request-ID"] = response.headers["x-request-id"]
    assert_problem(response, 413, "REQUEST_TOO_LARGE")
    assert response.consumed == 0 and counts(env) == (0, 0, 0)


@pytest.mark.parametrize(
    "header,value,status,code",
    [
        ("Authorization", "Bearer wrong", 401, "SOURCE_CREDENTIAL_INVALID"),
        ("Idempotency-Key", "other", 422, "EVENT_BATCH_INVALID"),
        ("Content-Type", "application/json", 415, "UNSUPPORTED_MEDIA_TYPE"),
    ],
)
def test_ambiguous_headers_are_rejected(http_ingestion, header, value, status, code):
    env = http_ingestion
    request_headers = [*headers(env).items(), (header, value)]
    response = asyncio.run(raw_request(env.app, request_headers, [body(event())]))
    response.headers["X-Request-ID"] = response.headers["x-request-id"]
    assert_problem(response, status, code)
    assert counts(env) == (0, 0, 0)


def test_configured_limits_are_shared_with_http_reader(http_ingestion, monkeypatch):
    env = http_ingestion
    limits = IngestionLimits(max_body_bytes=200)
    env.app.dependency_overrides[get_ingestion_limits] = lambda: limits
    env.app.dependency_overrides.pop(get_ingestion_service)
    # Override only the session factory in production wiring, proving configured
    # limits and max_attempts reach the real service without changing its logic.
    monkeypatch.setattr(dependencies, "SessionLocal", env.sessions)
    assert_problem(post(env, event(payload={"data": "x" * 200})), 413, "REQUEST_TOO_LARGE")
    assert counts(env) == (0, 0, 0)


def test_production_dependencies_use_configured_factory_and_attempts(http_ingestion, monkeypatch):
    env = http_ingestion
    monkeypatch.setattr(dependencies, "SessionLocal", env.sessions)
    monkeypatch.setattr(settings, "outbox_max_attempts", 11)
    env.app.dependency_overrides.clear()
    data = assert_success(post(env), 202)
    with env.engine.connect() as connection:
        attempts = connection.scalar(
            select(OutboxJob.max_attempts).where(
                OutboxJob.ingestion_batch_id == UUID(data["batch_id"])
            )
        )
    assert attempts == 11 and counts(env) == (1, 1, 1)


@pytest.mark.parametrize("path,status", [("/api/v1/health/live", 200), ("/missing", 404)])
def test_server_request_id_on_other_responses(http_ingestion, path, status):
    supplied = str(uuid4())
    response = http_ingestion.client.get(path, headers={"X-Request-ID": supplied})
    assert response.status_code == status
    assert UUID(response.headers["X-Request-ID"]).version == 4
    assert response.headers["X-Request-ID"] != supplied


@pytest.fixture
def wire_server(http_ingestion):
    """Exercise the production Uvicorn command over TCP and the disposable PG database."""
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        port = reserved.getsockname()[1]
    environment = os.environ.copy()
    environment.update(
        DATABASE_URL=http_ingestion.engine.url.render_as_string(hide_password=False),
        OUTBOX_MAX_ATTEMPTS=str(settings.outbox_max_attempts),
    )
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--no-access-log",
        ],
        cwd=Path(__file__).resolve().parents[1],
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and process.poll() is None:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                break
        except OSError:
            time.sleep(0.05)
    else:
        if process.poll() is None:
            process.terminate()
        try:
            output, _ = process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            output, _ = process.communicate(timeout=5)
        pytest.fail(f"Uvicorn did not start: {output}")

    output_cache: list[str] = []

    def stop() -> str:
        if output_cache:
            return output_cache[0]
        if process.poll() is None:
            process.terminate()
        try:
            output, _ = process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            output, _ = process.communicate(timeout=5)
        output_cache.append(output)
        return output

    try:
        yield SimpleNamespace(port=port, stop=stop)
    finally:
        stop()


def wire_request(env, *, length=None, transfer_encoding=None, extra_lengths=(), path=ENDPOINT):
    lines = [
        f"POST {path} HTTP/1.1",
        "Host: localhost",
        "Connection: close",
        f"Authorization: Bearer {env.issued[0].secret}",
        "Content-Type: application/json",
        f"Idempotency-Key: wire-{uuid4().hex}",
    ]
    if length is not None:
        lines.append(f"Content-Length: {length}")
    lines.extend(f"Content-Length: {item}" for item in extra_lengths)
    if transfer_encoding is not None:
        lines.append(f"Transfer-Encoding: {transfer_encoding}")
    return ("\r\n".join([*lines, "", ""])).encode("ascii")


def wire_response(connection):
    response = http.client.HTTPResponse(connection)
    response.begin()
    content = response.read()
    return SimpleNamespace(
        status_code=response.status,
        content=content,
        text=content.decode("utf-8", errors="replace"),
        headers=response.headers,
        json=lambda: json.loads(content),
    )


def wire_send(port, data):
    with socket.create_connection(("127.0.0.1", port), timeout=5) as connection:
        connection.settimeout(5)
        try:
            connection.sendall(data)
        except (BrokenPipeError, ConnectionResetError):
            # The server can reject an oversized body before the sender finishes.
            pass
        return wire_response(connection)


def test_wire_chunked_body_without_content_length(http_ingestion, wire_server):
    env = http_ingestion
    content = body(event())
    chunks = [content[:17], content[17:]]
    encoded = b"".join(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n" for chunk in chunks)
    response = wire_send(
        wire_server.port,
        wire_request(env, transfer_encoding="chunked") + encoded + b"0\r\n\r\n",
    )
    assert_success(response, 202)
    assert counts(env) == (1, 1, 1)


def test_wire_missing_content_length_is_not_a_body_bypass(http_ingestion, wire_server):
    response = wire_send(wire_server.port, wire_request(http_ingestion))
    assert_problem(response, 400, "MALFORMED_JSON")
    assert counts(http_ingestion) == (0, 0, 0)


@pytest.mark.parametrize("length,extra", [("-1", ()), ("garbage", ()), ("1", ("2",))])
def test_wire_invalid_or_conflicting_content_lengths_are_transport_errors(
    http_ingestion, wire_server, length, extra
):
    response = wire_send(
        wire_server.port,
        wire_request(http_ingestion, length=length, extra_lengths=extra),
    )
    assert response.status_code == 400
    assert counts(http_ingestion) == (0, 0, 0)


def test_wire_understated_content_length_cannot_accept_extra_bytes(http_ingestion, wire_server):
    request = wire_request(http_ingestion, length="1") + b"{" + b"x" * (1024 * 1024 + 1)
    response = wire_send(wire_server.port, request)
    assert response.status_code == 400
    assert counts(http_ingestion) == (0, 0, 0)


def test_wire_oversized_chunked_body_returns_413(http_ingestion, wire_server):
    chunk = b" " * (256 * 1024)
    encoded = b"".join(b"40000\r\n" + chunk + b"\r\n" for _ in range(5))
    response = wire_send(
        wire_server.port,
        wire_request(http_ingestion, transfer_encoding="chunked") + encoded + b"0\r\n\r\n",
    )
    assert_problem(response, 413, "REQUEST_TOO_LARGE")
    assert counts(http_ingestion) == (0, 0, 0)


def test_wire_oversized_declared_body_returns_413(http_ingestion, wire_server):
    oversized = b" " * (1024 * 1024 + 1)
    response = wire_send(
        wire_server.port,
        wire_request(http_ingestion, length=len(oversized)) + oversized,
    )
    assert_problem(response, 413, "REQUEST_TOO_LARGE")
    assert counts(http_ingestion) == (0, 0, 0)


def test_wire_identical_duplicate_lengths_cannot_bypass_size_limit(http_ingestion, wire_server):
    oversized = b" " * (1024 * 1024 + 1)
    response = wire_send(
        wire_server.port,
        wire_request(http_ingestion, length=len(oversized), extra_lengths=(len(oversized),))
        + oversized,
    )
    assert response.status_code in {400, 413}
    assert counts(http_ingestion) == (0, 0, 0)


def test_wire_disconnect_during_body_does_not_commit(http_ingestion, wire_server):
    with socket.create_connection(("127.0.0.1", wire_server.port), timeout=5) as connection:
        connection.sendall(wire_request(http_ingestion, length="100000") + b"{" * 10)
    time.sleep(0.2)
    assert counts(http_ingestion) == (0, 0, 0)


def test_wire_slow_body_waits_then_commits_after_completion(http_ingestion, wire_server):
    content = body(event())
    with socket.create_connection(("127.0.0.1", wire_server.port), timeout=5) as connection:
        connection.settimeout(5)
        connection.sendall(wire_request(http_ingestion, length=len(content)) + content[:10])
        time.sleep(0.2)
        assert counts(http_ingestion) == (0, 0, 0)
        connection.sendall(content[10:])
        response = wire_response(connection)
    assert_success(response, 202)
    assert counts(http_ingestion) == (1, 1, 1)


def test_wire_query_credential_is_absent_from_uvicorn_and_application_logs(
    http_ingestion, wire_server, caplog
):
    fake_secret = "snt_v1_" + "A" * 43
    request = (
        f"GET /api/v1/health/live?token={fake_secret} HTTP/1.1\r\n"
        "Host: localhost\r\nConnection: close\r\n\r\n"
    ).encode("ascii")
    with caplog.at_level(logging.DEBUG):
        response = wire_send(wire_server.port, request)
    assert response.status_code == 200
    output = wire_server.stop()
    assert fake_secret not in output + response.text + caplog.text


def test_real_uvicorn_rejects_over_ceiling_startup():
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith("INGESTION_MAX_")
    }
    environment.update(OUTBOX_MAX_ATTEMPTS="5", INGESTION_MAX_BODY_BYTES="1048577")
    result = subprocess.run(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "0"],
        cwd=Path(__file__).resolve().parents[1],
        env=environment,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode != 0
    assert "ingestion_max_body_bytes" in result.stderr
