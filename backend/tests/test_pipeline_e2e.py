"""Real HTTP, credential, PostgreSQL outbox, and worker-loop integration."""

# Ruff treats pytest fixture parameters as import redefinitions in this module.
# ruff: noqa: F811

from datetime import UTC, datetime, timedelta
from threading import Event
from uuid import UUID

import pytest
from ingestion_helpers import body, event
from pipeline_fixtures import security_events
from sqlalchemy import event as sa_event
from sqlalchemy import select, update
from test_http_ingestion import (
    assert_problem,
    assert_success,
    counts,
    headers,
    http_ingestion,  # noqa: F401 - registered by pytest as a fixture
    post,
)

from app.db.models import IngestionBatch, OutboxJob, SecurityEvent
from app.workers.handlers import PermanentJobFailure, ProcessingResult, TransientJobFailure
from app.workers.outbox import OutboxWorker
from app.workers.runner import serve

pytestmark = pytest.mark.postgres


def rows(env, model, batch_id):
    with env.engine.connect() as connection:
        return connection.execute(
            select(model.__table__).where(model.ingestion_batch_id == batch_id)
        ).all()


def worker(env, handler=None, *, worker_id=None):
    return OutboxWorker(
        env.sessions,
        {} if handler is None else {"event_batch.process": handler},
        lease_seconds=60,
        retry_base_seconds=1,
        retry_cap_seconds=300,
        worker_id=worker_id,
        jitter=lambda low, high: high,
    )


def normalize(work, effects):
    for record in work.events:
        effects.set_normalized(
            record.id, {"schema_version": "test-1", "event_type": record.event_type}
        )
    return ProcessingResult(len(work.events))


def test_http_to_real_worker_loop_preserves_evidence_and_tenant(
    http_ingestion, monkeypatch, tmp_path
):
    from app.workers import runner

    env = http_ingestion
    evidence = security_events()
    response = post(env, *evidence, key="pipeline-success")
    assert_success(response, 202)
    batch_id = UUID(response.json()["batch_id"])
    assert counts(env) == (1, 4, 1)
    assert rows(env, OutboxJob, batch_id)[0].status == "pending"
    seen = []
    stop = Event()

    def handler(work, effects):
        assert work.organization_id == env.orgs[0]
        assert work.source_id == env.sources[0]
        assert work.batch_id == batch_id
        assert work.job_id == rows(env, OutboxJob, batch_id)[0].id
        assert {item.event_class for item in work.events} == {
            "authentication",
            "process",
            "network",
        }
        seen.extend(item.external_event_id for item in work.events)
        result = normalize(work, effects)
        stop.set()
        return result

    monkeypatch.setattr(runner, "HEARTBEAT", tmp_path / "pipeline-heartbeat.json")
    candidate = worker(env, handler)
    serve(candidate, stop, 1)
    assert set(seen) == {item["external_event_id"] for item in evidence}
    assert rows(env, OutboxJob, batch_id)[0].status == "completed"
    assert rows(env, OutboxJob, batch_id)[0].attempts == 1
    with env.engine.connect() as connection:
        batch = connection.execute(
            select(IngestionBatch.__table__).where(IngestionBatch.id == batch_id)
        ).one()
    assert batch.status == "processed"
    persisted = rows(env, SecurityEvent, batch_id)
    assert len(persisted) == 4
    for item in persisted:
        original = next(
            value for value in evidence if value["external_event_id"] == item.external_event_id
        )
        assert item.organization_id == env.orgs[0] and item.source_id == env.sources[0]
        assert item.raw_payload == original
        assert item.normalized_payload == {
            "schema_version": "test-1",
            "event_type": item.event_type,
        }


def test_rejections_leave_no_pipeline_work(http_ingestion):
    env = http_ingestion
    invalid_auth = env.client.post(
        "/api/v1/events/batch",
        content=body(event("bad-auth")),
        headers={**headers(env, key="bad-auth"), "Authorization": "Bearer snt_v1_invalid"},
    )
    assert_problem(invalid_auth, 401, "SOURCE_CREDENTIAL_INVALID")
    assert counts(env) == (0, 0, 0)
    invalid_batch = post(env, event("bad-event", event_class="unsupported"), key="bad-batch")
    assert_problem(invalid_batch, 422, "EVENT_BATCH_INVALID")
    assert counts(env) == (0, 0, 0)
    oversized = env.client.post(
        "/api/v1/events/batch",
        content=body(event("large", payload={"blob": "x" * 1_048_576})),
        headers=headers(env, key="large"),
    )
    assert_problem(oversized, 413, "REQUEST_TOO_LARGE")
    assert counts(env) == (0, 0, 0)


def test_http_replay_and_all_duplicate_batch_create_no_extra_work(http_ingestion):
    env = http_ingestion
    first = post(env, event("same-evidence"), key="pipeline-original")
    assert_success(first, 202)
    replay = post(env, event("same-evidence"), key="pipeline-original")
    assert_success(replay, 202)
    assert replay.json() == first.json()
    assert replay.headers["Idempotent-Replay"] == "true"
    duplicate = post(env, event("same-evidence"), key="pipeline-duplicate")
    assert_success(duplicate, 200)
    assert duplicate.json()["accepted_count"] == 0
    assert duplicate.json()["duplicate_count"] == 1
    assert counts(env) == (2, 1, 1)
    assert rows(env, OutboxJob, UUID(first.json()["batch_id"]))[0].status == "pending"


def test_http_storage_failure_leaves_no_pipeline_work(http_ingestion):
    env = http_ingestion

    def fail_outbox(connection, cursor, statement, parameters, context, executemany):
        if statement.startswith("INSERT INTO outbox_jobs"):
            connection.exec_driver_sql("SELECT 1 / 0")

    sa_event.listen(env.engine, "before_cursor_execute", fail_outbox)
    try:
        response = post(env, event("write-failure"), key="write-failure")
    finally:
        sa_event.remove(env.engine, "before_cursor_execute", fail_outbox)
    assert_problem(response, 503, "INGESTION_UNAVAILABLE")
    assert counts(env) == (0, 0, 0)


def test_interrupted_claim_recovers_after_lease_expiry(http_ingestion):
    env = http_ingestion
    response = post(env, event("interrupted"), key="interrupted")
    batch_id = UUID(response.json()["batch_id"])
    first = worker(env, normalize, worker_id="first-process")
    claim = first.claim_one()
    assert claim is not None and claim.attempt == 1
    assert rows(env, OutboxJob, batch_id)[0].status == "processing"
    assert worker(env, normalize, worker_id="restarted-process").run_once() is None
    with env.engine.begin() as connection:
        connection.execute(
            update(OutboxJob)
            .where(OutboxJob.ingestion_batch_id == batch_id)
            .values(lease_expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
    recovered = worker(env, normalize, worker_id="restarted-process").run_once()
    assert recovered.outcome == "completed" and recovered.attempt == 2
    assert rows(env, OutboxJob, batch_id)[0].status == "completed"
    assert rows(env, SecurityEvent, batch_id)[0].raw_payload["external_event_id"] == "interrupted"


def test_transient_then_success_and_permanent_failure_keep_evidence(http_ingestion):
    env = http_ingestion
    retry_response = post(env, event("retry-evidence"), key="retry-evidence")
    retry_id = UUID(retry_response.json()["batch_id"])
    calls = 0

    def flaky(work, effects):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise TransientJobFailure("TEST_TRANSIENT")
        return normalize(work, effects)

    candidate = worker(env, flaky)
    assert candidate.run_once().outcome == "pending"
    assert rows(env, OutboxJob, retry_id)[0].attempts == 1
    assert rows(env, SecurityEvent, retry_id)[0].normalized_payload is None
    with env.engine.begin() as connection:
        connection.execute(
            update(OutboxJob)
            .where(OutboxJob.ingestion_batch_id == retry_id)
            .values(available_at=datetime.now(UTC) - timedelta(seconds=1))
        )
    assert candidate.run_once().outcome == "completed"
    assert rows(env, OutboxJob, retry_id)[0].attempts == 2
    permanent_response = post(env, event("permanent-evidence"), key="permanent-evidence")
    permanent_id = UUID(permanent_response.json()["batch_id"])

    def permanent(work, effects):
        raise PermanentJobFailure("TEST_PERMANENT")

    assert worker(env, permanent).run_once().outcome == "dead_letter"
    assert rows(env, OutboxJob, permanent_id)[0].last_error_code == "TEST_PERMANENT"
    assert (
        rows(env, SecurityEvent, permanent_id)[0].raw_payload["external_event_id"]
        == "permanent-evidence"
    )
    with env.engine.connect() as connection:
        batch = connection.execute(
            select(IngestionBatch.__table__).where(IngestionBatch.id == permanent_id)
        ).one()
    assert batch.status == "failed"


def test_missing_processor_keeps_accepted_batch_pending(http_ingestion):
    env = http_ingestion
    response = post(env, event("not-yet-processed"), key="no-processor")
    batch_id = UUID(response.json()["batch_id"])
    assert worker(env).run_once() is None
    job = rows(env, OutboxJob, batch_id)[0]
    assert job.status == "pending" and job.attempts == 0
    assert rows(env, SecurityEvent, batch_id)[0].normalized_payload is None
