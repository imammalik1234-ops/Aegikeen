"""Real PostgreSQL tests for durable claiming and fenced outbox transitions."""

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier, Event, Thread
from time import sleep
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from ingestion_helpers import body, event
from sqlalchemy import create_engine, func, select, text, update
from sqlalchemy import event as sa_event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from app.db.models import IngestionBatch, Organization, OutboxJob, SecurityEvent, SecuritySource
from app.modules.ingestion.service import IngestionService, VerifiedSourceContext
from app.workers.handlers import (
    PermanentJobFailure,
    ProcessingResult,
    TransientJobFailure,
)
from app.workers.outbox import Claim, OutboxWorker
from app.workers.runner import serve

pytestmark = pytest.mark.postgres


@pytest.fixture
def outbox(domain_engine: Engine):
    organization_id, source_id = uuid4(), uuid4()
    context = VerifiedSourceContext(organization_id, source_id)
    with domain_engine.begin() as connection:
        connection.execute(
            Organization.__table__.insert().values(
                id=organization_id,
                name="Worker test",
                slug=f"worker-{organization_id.hex}",
                status="active",
            )
        )
        connection.execute(
            SecuritySource.__table__.insert().values(
                id=source_id,
                organization_id=organization_id,
                name="Worker source",
                source_type="agent",
                status="active",
            )
        )
    sessions = sessionmaker(bind=domain_engine, expire_on_commit=False, autoflush=False)

    def submit(key: str, *events: dict, attempts: int = 3) -> UUID:
        result = IngestionService(sessions, max_attempts=attempts).ingest(
            context, key, body(*events)
        )
        return UUID(result.response["batch_id"])

    def worker(handler=None, *, worker_id=None, lease_seconds=60):
        handlers = {} if handler is None else {"event_batch.process": handler}
        return OutboxWorker(
            sessions,
            handlers,
            lease_seconds=lease_seconds,
            retry_base_seconds=2,
            retry_cap_seconds=60,
            worker_id=worker_id,
            jitter=lambda low, high: high,
        )

    try:
        yield domain_engine, sessions, context, submit, worker
    finally:
        with domain_engine.begin() as connection:
            for model in (OutboxJob, SecurityEvent, IngestionBatch, SecuritySource):
                connection.execute(
                    model.__table__.delete().where(model.organization_id == organization_id)
                )
            connection.execute(
                Organization.__table__.delete().where(Organization.id == organization_id)
            )


def row(engine: Engine, model, **filters):
    with engine.connect() as connection:
        return connection.execute(select(model.__table__).filter_by(**filters)).one()


def success(work, effects):
    for item in work.events:
        effects.set_normalized(item.id, {"worker_test": True})
    return ProcessingResult(processed_events=len(work.events))


def test_ingestion_creates_eligible_job_and_duplicates_create_no_work(outbox):
    engine, _, context, submit, worker = outbox
    batch_id = submit("first", event("same"))
    duplicate_id = submit("second", event("same"))
    assert row(engine, IngestionBatch, id=duplicate_id).status == "duplicate"
    with engine.connect() as connection:
        assert (
            connection.scalar(
                select(func.count())
                .select_from(OutboxJob)
                .where(OutboxJob.organization_id == context.organization_id)
            )
            == 1
        )
    claim = worker(success).claim_one()
    assert isinstance(claim, Claim) and claim.batch_id == batch_id and claim.attempt == 1
    assert row(engine, IngestionBatch, id=batch_id).status == "processing"


def test_success_commits_handler_effects_and_completion_together(outbox):
    engine, sessions, _, submit, worker = outbox
    batch_id = submit("success", event("success"))

    def committed_claim(work, effects):
        with sessions() as observer:
            observed = observer.scalar(select(OutboxJob).where(OutboxJob.id == work.job_id))
            assert observed.status == "processing" and observed.attempts == 1
        return success(work, effects)

    result = worker(committed_claim).run_once()
    assert result.outcome == "completed"
    job = row(engine, OutboxJob, ingestion_batch_id=batch_id)
    batch = row(engine, IngestionBatch, id=batch_id)
    security_event = row(engine, SecurityEvent, ingestion_batch_id=batch_id)
    assert job.status == "completed" and job.completed_at is not None
    assert job.locked_by is None and job.lease_expires_at is None
    assert batch.status == "processed" and batch.processed_at is not None
    assert security_event.raw_payload == event("success")
    assert security_event.normalized_payload == {"worker_test": True}


def test_two_workers_cannot_claim_same_active_job(outbox):
    engine, _, _, submit, worker = outbox
    batch_id = submit("concurrent", event("concurrent"))
    barrier = Barrier(2)

    def attempt(index):
        candidate = worker(success, worker_id=f"worker-{index}")
        barrier.wait(timeout=10)
        return candidate.claim_one()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, (1, 2)))
    assert sum(isinstance(item, Claim) for item in results) == 1
    assert sum(item is None for item in results) == 1
    assert row(engine, OutboxJob, ingestion_batch_id=batch_id).attempts == 1


def test_two_workers_claim_distinct_jobs_concurrently(outbox):
    engine, _, _, submit, worker = outbox
    expected = {
        submit("parallel-first", event("parallel-first")),
        submit("parallel-second", event("parallel-second")),
    }
    barrier = Barrier(2)

    def attempt(index):
        candidate = worker(success, worker_id=f"parallel-worker-{index}")
        barrier.wait(timeout=10)
        return candidate.claim_one()

    with ThreadPoolExecutor(max_workers=2) as pool:
        claims = list(pool.map(attempt, (1, 2)))
    assert all(isinstance(claim, Claim) for claim in claims)
    assert {claim.batch_id for claim in claims} == expected
    for batch_id in expected:
        job = row(engine, OutboxJob, ingestion_batch_id=batch_id)
        assert job.status == "processing" and job.attempts == 1


def test_claim_order_and_future_availability(outbox):
    engine, _, _, submit, worker = outbox
    first = submit("order-first", event("first"))
    second = submit("order-second", event("second"))
    future = submit("order-future", event("future"))
    now = datetime.now(UTC)
    with engine.begin() as connection:
        for batch_id, available in (
            (first, now - timedelta(minutes=1)),
            (second, now - timedelta(minutes=2)),
            (future, now + timedelta(hours=1)),
        ):
            connection.execute(
                update(OutboxJob)
                .where(OutboxJob.ingestion_batch_id == batch_id)
                .values(available_at=available)
            )
    candidate = worker(success)
    assert candidate.claim_one().batch_id == second
    assert candidate.claim_one().batch_id == first
    assert candidate.claim_one() is None
    assert row(engine, OutboxJob, ingestion_batch_id=future).status == "pending"


def test_expired_lease_reclaimed_and_stale_owner_is_fenced(outbox):
    engine, _, _, submit, worker = outbox
    batch_id = submit("reclaim", event("reclaim"))
    old_worker = worker(success, worker_id="old")
    old_claim = old_worker.claim_one()
    assert isinstance(old_claim, Claim)
    with engine.begin() as connection:
        connection.execute(
            update(OutboxJob)
            .where(OutboxJob.ingestion_batch_id == batch_id)
            .values(lease_expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
    new_worker = worker(success, worker_id="new")
    new_claim = new_worker.claim_one()
    assert isinstance(new_claim, Claim) and new_claim.attempt == 2
    assert old_worker._fail(old_claim, "STALE", permanent=False) == "lease_lost"
    assert new_worker._execute(new_claim) == "completed"
    job = row(engine, OutboxJob, ingestion_batch_id=batch_id)
    assert job.status == "completed" and job.attempts == 2
    assert job.last_error_code is None


def test_stale_worker_cannot_complete_after_reclaim(outbox):
    engine, _, _, submit, worker = outbox
    batch_id = submit("reclaim-stale", event("reclaim-stale"))
    old_worker = worker(success, worker_id="old")
    old_claim = old_worker.claim_one()
    with engine.begin() as connection:
        connection.execute(
            update(OutboxJob)
            .where(OutboxJob.ingestion_batch_id == batch_id)
            .values(lease_expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
    new_worker = worker(success, worker_id="new")
    assert new_worker.run_once().outcome == "completed"
    from app.workers.outbox import LeaseLost

    with pytest.raises(LeaseLost):
        old_worker._execute(old_claim)
    assert row(engine, OutboxJob, ingestion_batch_id=batch_id).status == "completed"


def test_handler_lock_prevents_concurrent_claim_until_transition(outbox):
    engine, _, _, submit, worker = outbox
    batch_id = submit("handler-lock", event("handler-lock"))
    second_worker = worker(success, worker_id="second")

    def while_processing(work, effects):
        assert second_worker.claim_one() is None
        return success(work, effects)

    assert worker(while_processing, worker_id="first").run_once().outcome == "completed"
    assert row(engine, OutboxJob, ingestion_batch_id=batch_id).attempts == 1


def test_handler_effects_roll_back_if_lease_expires_during_work(outbox):
    engine, _, _, submit, worker = outbox
    batch_id = submit("slow", event("slow"))

    def slow(work, effects):
        effects.set_normalized(work.events[0].id, {"must_rollback": True})
        sleep(1.2)
        return ProcessingResult(processed_events=len(work.events))

    assert worker(slow, lease_seconds=1).run_once().outcome == "lease_lost"
    assert row(engine, SecurityEvent, ingestion_batch_id=batch_id).normalized_payload is None
    assert row(engine, OutboxJob, ingestion_batch_id=batch_id).status == "processing"
    assert worker(success).run_once().outcome == "completed"
    assert row(engine, OutboxJob, ingestion_batch_id=batch_id).attempts == 2


def test_transient_retry_backoff_then_exhaustion(outbox):
    engine, _, _, submit, worker = outbox
    batch_id = submit("retry", event("retry"), attempts=2)

    def transient(work, effects):
        raise TransientJobFailure("UPSTREAM_TEMPORARY")

    candidate = worker(transient)
    first = candidate.run_once()
    job = row(engine, OutboxJob, ingestion_batch_id=batch_id)
    assert first.outcome == "pending" and job.attempts == 1
    assert job.last_error_code == "UPSTREAM_TEMPORARY"
    assert job.available_at > datetime.now(UTC)
    assert candidate.claim_one() is None
    with engine.begin() as connection:
        connection.execute(
            update(OutboxJob)
            .where(OutboxJob.ingestion_batch_id == batch_id)
            .values(available_at=datetime.now(UTC) - timedelta(seconds=1))
        )
    second = candidate.run_once()
    job = row(engine, OutboxJob, ingestion_batch_id=batch_id)
    assert second.outcome == "dead_letter" and job.attempts == 2
    assert row(engine, IngestionBatch, id=batch_id).status == "failed"
    assert candidate.claim_one() is None


def test_backoff_uses_bounded_equal_jitter(outbox):
    _, sessions, _, _, _ = outbox
    low = OutboxWorker(
        sessions,
        {},
        lease_seconds=60,
        retry_base_seconds=1,
        retry_cap_seconds=300,
        jitter=lambda lower, upper: lower,
    )
    high = OutboxWorker(
        sessions,
        {},
        lease_seconds=60,
        retry_base_seconds=1,
        retry_cap_seconds=300,
        jitter=lambda lower, upper: upper,
    )
    assert low._backoff(1) == timedelta(milliseconds=500)
    assert high._backoff(1) == timedelta(seconds=1)
    assert low._backoff(10) == timedelta(seconds=150)
    assert high._backoff(10) == timedelta(seconds=300)


def test_permanent_failure_and_unavailable_handler_lifecycle(outbox):
    engine, _, _, submit, worker = outbox
    permanent_id = submit("permanent", event("permanent"))

    def permanent(work, effects):
        raise PermanentJobFailure("UNSUPPORTED_CONTRACT")

    assert worker(permanent).run_once().outcome == "dead_letter"
    assert row(engine, OutboxJob, ingestion_batch_id=permanent_id).last_error_code == (
        "UNSUPPORTED_CONTRACT"
    )
    waiting_id = submit("waiting", event("waiting"))
    assert worker().run_once() is None
    waiting_job = row(engine, OutboxJob, ingestion_batch_id=waiting_id)
    assert waiting_job.status == "pending" and waiting_job.attempts == 0
    assert row(engine, IngestionBatch, id=waiting_id).status == "accepted"
    assert worker(success).run_once().outcome == "completed"
    assert row(engine, OutboxJob, ingestion_batch_id=waiting_id).status == "completed"

    unsupported_id = submit("unsupported", event("unsupported"))
    with engine.begin() as connection:
        connection.execute(
            update(OutboxJob)
            .where(OutboxJob.ingestion_batch_id == unsupported_id)
            .values(job_type="unknown.job")
        )
    assert worker().run_once().outcome == "dead_letter"
    assert row(engine, OutboxJob, ingestion_batch_id=unsupported_id).last_error_code == (
        "UNSUPPORTED_JOB_TYPE"
    )


def test_expired_known_job_waits_for_handler_without_consuming_attempts(outbox):
    engine, _, _, submit, worker = outbox
    batch_id = submit("missing-after-crash", event("missing-after-crash"))
    assert worker(success).claim_one().attempt == 1
    with engine.begin() as connection:
        connection.execute(
            update(OutboxJob)
            .where(OutboxJob.ingestion_batch_id == batch_id)
            .values(lease_expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
    assert worker().run_once() is None
    waiting = row(engine, OutboxJob, ingestion_batch_id=batch_id)
    assert waiting.status == "processing" and waiting.attempts == 1
    assert worker(success).run_once().outcome == "completed"
    assert row(engine, OutboxJob, ingestion_batch_id=batch_id).attempts == 2


def test_handler_write_rolls_back_on_failure(outbox):
    engine, _, _, submit, worker = outbox
    batch_id = submit("rollback", event("rollback"))

    def failing(work, effects):
        effects.set_normalized(work.events[0].id, {"should_rollback": True})
        raise TransientJobFailure("TEMPORARY")

    assert worker(failing).run_once().outcome == "pending"
    assert row(engine, SecurityEvent, ingestion_batch_id=batch_id).normalized_payload is None
    assert row(engine, OutboxJob, ingestion_batch_id=batch_id).status == "pending"


def test_handler_receives_detached_evidence_and_scoped_effects(outbox):
    engine, _, _, submit, worker = outbox
    first = submit("scoped-first", event("scoped-first", payload={"nested": {"value": "original"}}))
    second = submit("scoped-second", event("scoped-second"))
    foreign_event = row(engine, SecurityEvent, ingestion_batch_id=second)

    def attempted_cross_batch_write(work, effects):
        work.events[0].raw_payload["payload"]["nested"]["value"] = "changed"
        effects.set_normalized(work.events[0].id, {"temporary": True})
        effects.set_normalized(foreign_event.id, {"wrong_batch": True})
        return ProcessingResult(processed_events=1)

    outcome = worker(attempted_cross_batch_write).run_once()
    assert outcome.outcome == "dead_letter"
    assert row(engine, OutboxJob, ingestion_batch_id=first).last_error_code == (
        "EVENT_REFERENCE_INVALID"
    )
    assert row(engine, SecurityEvent, ingestion_batch_id=first).normalized_payload is None
    assert (
        row(engine, SecurityEvent, ingestion_batch_id=first).raw_payload["payload"]["nested"][
            "value"
        ]
        == "original"
    )
    assert row(engine, SecurityEvent, ingestion_batch_id=second).normalized_payload is None


def test_handler_cannot_complete_without_durable_normalization(outbox):
    engine, _, _, submit, worker = outbox
    batch_id = submit("no-effects", event("no-effects"))

    def no_effects(work, effects):
        return ProcessingResult(processed_events=len(work.events))

    assert worker(no_effects).run_once().outcome == "dead_letter"
    assert row(engine, OutboxJob, ingestion_batch_id=batch_id).last_error_code == (
        "HANDLER_RESULT_INVALID"
    )
    assert row(engine, IngestionBatch, id=batch_id).status == "failed"


def test_expired_lease_at_max_attempts_is_recovered_to_dead_letter(outbox):
    engine, _, _, submit, worker = outbox
    batch_id = submit("crashed", event("crashed"), attempts=1)
    candidate = worker(success)
    assert candidate.claim_one().attempt == 1
    with engine.begin() as connection:
        connection.execute(
            update(OutboxJob)
            .where(OutboxJob.ingestion_batch_id == batch_id)
            .values(lease_expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
    assert candidate.claim_one().outcome == "dead_letter"
    assert row(engine, OutboxJob, ingestion_batch_id=batch_id).status == "dead_letter"
    assert row(engine, IngestionBatch, id=batch_id).status == "failed"


def test_claim_transaction_rolls_back_if_batch_transition_fails(outbox, monkeypatch):
    engine, _, _, submit, worker = outbox
    batch_id = submit("claim-rollback", event("claim-rollback"))
    candidate = worker(success)

    def fail_batch(*args):
        raise RuntimeError("injected failure")

    with monkeypatch.context() as patch:
        patch.setattr(candidate, "_set_batch_status", fail_batch)
        with pytest.raises(RuntimeError):
            candidate.claim_one()
    job = row(engine, OutboxJob, ingestion_batch_id=batch_id)
    assert job.status == "pending" and job.attempts == 0 and job.locked_by is None
    assert row(engine, IngestionBatch, id=batch_id).status == "accepted"
    assert isinstance(candidate.claim_one(), Claim)


def test_unexpected_handler_error_is_safe_and_retryable(outbox, caplog, monkeypatch):
    engine, _, _, submit, worker = outbox
    batch_id = submit("unexpected", event("unexpected"))
    secret = "snt_v1_secret-never-log"

    def broken(work, effects):
        raise RuntimeError(secret)

    monkeypatch.setattr(logging.getLogger("sentinel.worker"), "disabled", False)
    with caplog.at_level("ERROR", logger="sentinel.worker"):
        assert worker(broken).run_once().outcome == "pending"
    assert secret not in caplog.text
    assert "handler_unexpected" in caplog.text
    assert row(engine, OutboxJob, ingestion_batch_id=batch_id).last_error_code == (
        "HANDLER_UNEXPECTED"
    )


def test_shutdown_during_polling_and_after_inflight_handler(outbox, monkeypatch):
    from app.workers import runner

    engine, _, _, submit, worker = outbox
    stop = Event()
    monkeypatch.setattr(runner, "_heartbeat", lambda worker_id: None)
    idle = Mock(worker_id="idle", run_once=Mock(return_value=None))
    thread = Thread(target=serve, args=(idle, stop, 30))
    thread.start()
    stop.set()
    thread.join(timeout=2)
    assert not thread.is_alive()

    batch_id = submit("shutdown", event("shutdown"))
    stop.clear()

    def finish_then_stop(work, effects):
        stop.set()
        return success(work, effects)

    serve(worker(finish_then_stop), stop, 30)
    assert row(engine, OutboxJob, ingestion_batch_id=batch_id).status == "completed"


def test_database_poll_failure_then_recovery(outbox, monkeypatch, caplog):
    from app.workers import runner

    engine, _, _, submit, worker = outbox
    batch_id = submit("db-recovery", event("db-recovery"))
    actual = worker(success)
    stop = Event()
    calls = 0

    def fail_once():
        nonlocal calls
        calls += 1
        if calls == 1:
            raise ConnectionError("secret-database-url")
        outcome = actual.run_once()
        stop.set()
        return outcome

    intermittent = Mock(worker_id=actual.worker_id, run_once=fail_once)
    monkeypatch.setattr(runner, "_heartbeat", lambda worker_id: None)
    with caplog.at_level("ERROR", logger="sentinel.worker"):
        serve(intermittent, stop, 1)
    assert calls == 2
    assert "secret-database-url" not in caplog.text
    assert row(engine, OutboxJob, ingestion_batch_id=batch_id).status == "completed"


def test_postgresql_connection_termination_recovers_without_losing_job(outbox, monkeypatch, caplog):
    from app.workers import runner

    engine, _, _, submit, _ = outbox
    batch_id = submit("connection-killed", event("connection-killed"))
    worker_engine = create_engine(engine.url, pool_pre_ping=True)
    sessions = sessionmaker(bind=worker_engine, expire_on_commit=False, autoflush=False)
    killed = False

    @sa_event.listens_for(worker_engine, "before_cursor_execute")
    def terminate_once(connection, cursor, statement, parameters, context, executemany):
        nonlocal killed
        if killed or "clock_timestamp" not in statement:
            return
        killed = True
        cursor.execute("SELECT current_database(), pg_backend_pid()")
        database_name, pid = cursor.fetchone()
        assert database_name.startswith("sentinel_test_")
        with engine.begin() as killer:
            assert killer.scalar(text("SELECT pg_terminate_backend(:pid)"), {"pid": pid})
            for _ in range(100):
                if not killer.scalar(
                    text("SELECT EXISTS (SELECT 1 FROM pg_stat_activity WHERE pid = :pid)"),
                    {"pid": pid},
                ):
                    break
                sleep(0.01)
            else:
                pytest.fail("The disposable worker connection did not terminate")

    candidate = OutboxWorker(
        sessions,
        {"event_batch.process": success},
        lease_seconds=60,
        retry_base_seconds=2,
        retry_cap_seconds=60,
    )
    stop = Event()
    calls = 0

    def run_until_done():
        nonlocal calls
        calls += 1
        outcome = candidate.run_once()
        if (outcome is not None and outcome.outcome == "completed") or calls >= 5:
            stop.set()
        return outcome

    intermittent = Mock(worker_id=candidate.worker_id, run_once=run_until_done)
    monkeypatch.setattr(runner, "_heartbeat", lambda worker_id: None)
    monkeypatch.setattr(logging.getLogger("sentinel.worker"), "disabled", False)
    try:
        with caplog.at_level("ERROR", logger="sentinel.worker"):
            serve(intermittent, stop, 1)
        assert killed
        assert calls >= 2
        assert "database_unavailable" in caplog.text
        assert row(engine, OutboxJob, ingestion_batch_id=batch_id).status == "completed"
        assert row(engine, OutboxJob, ingestion_batch_id=batch_id).attempts == 1
    finally:
        worker_engine.dispose()


def test_worker_logs_structured_safe_outcome(outbox, caplog, monkeypatch):
    _, _, _, submit, worker = outbox
    submit("logged", event("logged"))
    monkeypatch.setattr(logging.getLogger("sentinel.worker"), "disabled", False)
    with caplog.at_level("INFO", logger="sentinel.worker"):
        outcome = worker(success).run_once()
    record = json.loads(caplog.records[-1].message)
    assert record["job_id"] == str(outcome.job_id)
    assert record["job_type"] == "event_batch.process"
    assert record["outcome"] == "completed"
    assert record["attempt"] == 1
    assert record["duration_ms"] >= 0
    assert "raw_payload" not in caplog.text
    assert "snt_v1_" not in caplog.text


def test_health_can_query_claim_path_without_mutating_job(outbox, monkeypatch, tmp_path):
    from app.workers import runner

    engine, sessions, _, submit, _ = outbox
    batch_id = submit("healthy", event("healthy"))
    monkeypatch.setattr(runner, "SessionLocal", sessions)
    monkeypatch.setattr(runner, "HEARTBEAT", tmp_path / "heartbeat.json")
    runner._heartbeat("health-test")
    assert runner.health(10) == {"alive": True, "database": True, "claim_ready": True}
    assert row(engine, OutboxJob, ingestion_batch_id=batch_id).status == "pending"
