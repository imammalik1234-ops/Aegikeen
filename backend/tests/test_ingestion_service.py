from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Barrier
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from ingestion_helpers import body, event
from sqlalchemy import event as sa_event
from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from app.db.models import IngestionBatch, Organization, OutboxJob, SecurityEvent, SecuritySource
from app.modules.ingestion.errors import IngestionError
from app.modules.ingestion.service import IngestionService, VerifiedSourceContext
from app.modules.ingestion.validation import canonical_json, validate_batch

pytestmark = pytest.mark.postgres


@pytest.fixture
def ingestion(domain_engine: Engine):
    organizations = [uuid4(), uuid4()]
    contexts = [
        VerifiedSourceContext(organizations[0], uuid4()),
        VerifiedSourceContext(organizations[0], uuid4()),
        VerifiedSourceContext(organizations[1], uuid4()),
    ]
    with domain_engine.begin() as connection:
        for identifier in organizations:
            connection.execute(
                Organization.__table__.insert().values(
                    id=identifier,
                    name="Ingestion test",
                    slug=f"ingest-{identifier.hex}",
                    status="active",
                )
            )
        for context in contexts:
            connection.execute(
                SecuritySource.__table__.insert().values(
                    id=context.source_id,
                    organization_id=context.organization_id,
                    name=str(context.source_id),
                    source_type="agent",
                    status="active",
                )
            )
    sessions = sessionmaker(bind=domain_engine, expire_on_commit=False, autoflush=False)

    @sa_event.listens_for(sessions, "after_begin")
    def bound_test_queries(session, transaction, connection):
        connection.exec_driver_sql("SET LOCAL statement_timeout = '10s'")

    service = IngestionService(sessions, max_attempts=5)
    try:
        yield domain_engine, sessions, service, contexts
    finally:
        with domain_engine.begin() as connection:
            for model in (OutboxJob, SecurityEvent, IngestionBatch, SecuritySource):
                connection.execute(
                    model.__table__.delete().where(model.organization_id.in_(organizations))
                )
            connection.execute(
                Organization.__table__.delete().where(Organization.id.in_(organizations))
            )


def counts(engine, context) -> tuple[int, int, int]:
    with engine.connect() as connection:
        return tuple(
            connection.scalar(
                select(func.count())
                .select_from(model)
                .where(model.organization_id == context.organization_id)
            )
            for model in (IngestionBatch, SecurityEvent, OutboxJob)
        )


def test_acceptance_commits_canonical_events_batch_and_outbox(ingestion) -> None:
    engine, _, service, contexts = ingestion
    context = contexts[0]
    wire = body(event("z", occurred_at="2026-11-12T16:30:00+08:00"), event("a"))
    result = service.ingest(context, "key", wire)
    assert not result.replayed
    assert result.response["status"] == "accepted"
    assert result.response["accepted_count"] == result.response["received_count"] == 2
    assert result.response["duplicate_count"] == 0
    assert [r["external_event_id"] for r in result.response["events"]] == ["z", "a"]
    assert counts(engine, context) == (1, 2, 1)
    validated = validate_batch(wire, "key")
    with engine.connect() as connection:
        batch = connection.execute(
            select(IngestionBatch.__table__).where(
                IngestionBatch.id == UUID(result.response["batch_id"])
            )
        ).one()
        assert batch.request_hash == validated.request_hash
        assert batch.response_snapshot == result.response
        assert batch.organization_id == context.organization_id
        assert batch.source_id == context.source_id
        job = connection.execute(
            select(OutboxJob.__table__).where(OutboxJob.ingestion_batch_id == batch.id)
        ).one()
        assert job.dedupe_key == str(batch.id)
        assert job.job_type == "event_batch.process" and job.status == "pending"
        assert job.attempts == 0 and job.max_attempts == 5
        for item in validated.events:
            persisted = connection.execute(
                select(SecurityEvent.__table__).where(
                    SecurityEvent.ingestion_batch_id == batch.id,
                    SecurityEvent.external_event_id == item.external_event_id,
                )
            ).one()
            assert persisted.raw_payload == item.envelope()
            assert persisted.payload_hash == item.payload_hash
            assert persisted.normalized_payload is None
            assert persisted.received_at.tzinfo is not None


@pytest.mark.parametrize(
    "changes",
    [
        {"event_class": "other"},
        {"occurred_at": None},
        {"severity": "critical"},
        {"source_id": "spoof"},
        {"organization_id": "spoof"},
    ],
)
def test_invalid_batch_does_not_open_a_session_or_write(ingestion, changes) -> None:
    engine, _, _, contexts = ingestion
    sessions = Mock(side_effect=AssertionError("validation opened a session"))
    service = IngestionService(sessions, max_attempts=5)
    with pytest.raises(IngestionError, match="EVENT_BATCH_INVALID"):
        service.ingest(contexts[0], "key", body(event("valid"), event("bad", **changes)))
    sessions.assert_not_called()
    assert counts(engine, contexts[0]) == (0, 0, 0)


def test_exact_retry_and_replay_after_batch_processing(ingestion) -> None:
    engine, _, service, contexts = ingestion
    first = service.ingest(contexts[0], "key", body(event()))
    snapshot = first.response.copy()
    with engine.begin() as connection:
        connection.execute(
            IngestionBatch.__table__.update()
            .where(IngestionBatch.id == UUID(first.response["batch_id"]))
            .values(status="processed")
        )
    replay = service.ingest(
        contexts[0], "key", body(event(occurred_at="2026-11-12T16:30:00+08:00"))
    )
    assert replay.replayed and replay.response == snapshot
    replay.response["events"].clear()
    assert service.ingest(contexts[0], "key", body(event())).response == snapshot
    assert counts(engine, contexts[0]) == (1, 1, 1)


def test_same_key_changed_content_conflicts_without_mutation(ingestion) -> None:
    engine, _, service, contexts = ingestion
    original = service.ingest(contexts[0], "key", body(event()))
    with pytest.raises(IngestionError, match="IDEMPOTENCY_KEY_REUSED"):
        service.ingest(contexts[0], "key", body(event(payload={"changed": True})))
    assert service.ingest(contexts[0], "key", body(event())).response == original.response
    assert counts(engine, contexts[0]) == (1, 1, 1)


def test_all_duplicate_and_mixed_batches(ingestion) -> None:
    engine, _, service, contexts = ingestion
    first = service.ingest(contexts[0], "first", body(event("shared")))
    duplicate = service.ingest(contexts[0], "second", body(event("shared")))
    assert duplicate.response["status"] == "duplicate"
    assert duplicate.response["accepted_count"] == 0 and duplicate.response["duplicate_count"] == 1
    assert duplicate.response["events"][0]["event_id"] == first.response["events"][0]["event_id"]
    assert counts(engine, contexts[0]) == (2, 1, 1)
    assert service.ingest(contexts[0], "second", body(event("shared"))).replayed
    mixed = service.ingest(contexts[0], "third", body(event("new"), event("shared")))
    assert mixed.response["accepted_count"] == mixed.response["duplicate_count"] == 1
    assert [r["outcome"] for r in mixed.response["events"]] == ["accepted", "duplicate"]
    assert counts(engine, contexts[0]) == (3, 2, 2)
    with engine.connect() as connection:
        jobs = connection.execute(
            select(OutboxJob.ingestion_batch_id, OutboxJob.dedupe_key).where(
                OutboxJob.organization_id == contexts[0].organization_id
            )
        ).all()
        assert len({key for _, key in jobs}) == 2
        assert all(str(batch_id) == key for batch_id, key in jobs)


def test_changed_event_rolls_back_other_new_events_and_batch(ingestion) -> None:
    engine, _, service, contexts = ingestion
    first = service.ingest(contexts[0], "first", body(event("z-existing")))
    with pytest.raises(IngestionError, match="EVENT_ID_CONFLICT"):
        service.ingest(
            contexts[0],
            "conflict",
            body(event("a-new"), event("z-existing", payload={"different": True})),
        )
    assert counts(engine, contexts[0]) == (1, 1, 1)
    assert (
        service.ingest(contexts[0], "first", body(event("z-existing"))).response == first.response
    )
    assert (
        service.ingest(contexts[0], "conflict", body(event("a-new"))).response["accepted_count"]
        == 1
    )


def test_verified_context_is_the_only_identity_authority(ingestion) -> None:
    engine, _, service, contexts = ingestion
    # Vendor fields are observations, never authority for ownership.
    wire = body(
        event(
            payload={
                "organization_id": str(contexts[2].organization_id),
                "source_id": str(contexts[2].source_id),
                "severity": "critical",
            }
        )
    )
    for context in contexts:
        assert not service.ingest(context, "same-key", wire).replayed
    with engine.connect() as connection:
        rows = connection.execute(
            select(SecurityEvent.organization_id, SecurityEvent.source_id).where(
                SecurityEvent.source_id.in_([c.source_id for c in contexts])
            )
        ).all()
        assert set(rows) == {(c.organization_id, c.source_id) for c in contexts}
    with pytest.raises(IngestionError, match="SOURCE_INGESTION_FORBIDDEN"):
        service.ingest(
            VerifiedSourceContext(contexts[0].organization_id, contexts[2].source_id),
            "bad-context",
            body(event()),
        )


def test_disabled_source_cannot_ingest_even_with_an_old_verified_context(ingestion) -> None:
    engine, _, service, contexts = ingestion
    with engine.begin() as connection:
        connection.execute(
            SecuritySource.__table__.update()
            .where(SecuritySource.id == contexts[0].source_id)
            .values(status="disabled")
        )
    with pytest.raises(IngestionError, match="SOURCE_INGESTION_FORBIDDEN"):
        service.ingest(contexts[0], "key", body(event()))
    assert counts(engine, contexts[0]) == (0, 0, 0)


def test_suspended_organization_cannot_ingest_with_a_previously_verified_context(ingestion):
    engine, _, service, contexts = ingestion
    with engine.begin() as connection:
        connection.execute(
            Organization.__table__.update()
            .where(Organization.id == contexts[0].organization_id)
            .values(status="suspended")
        )
    with pytest.raises(IngestionError, match="SOURCE_INGESTION_FORBIDDEN"):
        service.ingest(contexts[0], "suspended-after-authentication", body(event()))
    assert counts(engine, contexts[0]) == (0, 0, 0)


@contextmanager
def synchronize_batch_inserts(engine):
    barrier = Barrier(2, timeout=5)

    def before_insert(connection, cursor, statement, parameters, context, executemany):
        if statement.startswith("INSERT INTO ingestion_batches"):
            barrier.wait()

    sa_event.listen(engine, "before_cursor_execute", before_insert)
    try:
        yield
    finally:
        sa_event.remove(engine, "before_cursor_execute", before_insert)


def concurrently(ingestion, requests):
    engine, _, service, contexts = ingestion

    def accept(request):
        try:
            return service.ingest(contexts[0], *request)
        except IngestionError as error:
            return error

    with synchronize_batch_inserts(engine), ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(accept, request) for request in requests]
        return [future.result(timeout=15) for future in futures]


def test_concurrent_same_key_exact_requests(ingestion) -> None:
    results = concurrently(ingestion, [("same", body(event())), ("same", body(event()))])
    assert sorted(r.replayed for r in results) == [False, True]
    assert results[0].response == results[1].response
    assert counts(ingestion[0], ingestion[3][0]) == (1, 1, 1)


def test_concurrent_same_key_changed_requests(ingestion) -> None:
    results = concurrently(
        ingestion, [("same", body(event())), ("same", body(event(payload={"changed": True})))]
    )
    errors = [r for r in results if isinstance(r, IngestionError)]
    assert len(errors) == 1 and errors[0].code == "IDEMPOTENCY_KEY_REUSED"
    assert counts(ingestion[0], ingestion[3][0]) == (1, 1, 1)


@pytest.mark.parametrize("changed", [False, True])
def test_concurrent_event_identity_conflicts(ingestion, changed) -> None:
    other = event(payload={"changed": True}) if changed else event()
    results = concurrently(ingestion, [("first", body(event())), ("second", body(other))])
    errors = [r for r in results if isinstance(r, IngestionError)]
    if changed:
        assert len(errors) == 1 and errors[0].code == "EVENT_ID_CONFLICT"
        assert counts(ingestion[0], ingestion[3][0]) == (1, 1, 1)
    else:
        assert not errors
        assert sorted(r.response["status"] for r in results) == ["accepted", "duplicate"]
        assert counts(ingestion[0], ingestion[3][0]) == (2, 1, 1)


def test_concurrent_reversed_overlapping_batches_do_not_deadlock(ingestion) -> None:
    results = concurrently(
        ingestion,
        [("first", body(event("b"), event("a"))), ("second", body(event("a"), event("b")))],
    )
    assert all(not isinstance(r, IngestionError) for r in results)
    assert counts(ingestion[0], ingestion[3][0]) == (2, 2, 1)


@pytest.mark.parametrize("failure", ["batch", "second_event", "outbox", "commit"])
def test_database_failure_rolls_back_entire_acceptance(ingestion, failure) -> None:
    engine, sessions, service, contexts = ingestion
    event_inserts = 0

    def fail_statement(connection, cursor, statement, parameters, context, executemany):
        nonlocal event_inserts
        if statement.startswith("INSERT INTO security_events"):
            event_inserts += 1
        if (
            (failure == "batch" and statement.startswith("INSERT INTO ingestion_batches"))
            or (
                failure == "second_event"
                and statement.startswith("INSERT INTO security_events")
                and event_inserts == 2
            )
            or (failure == "outbox" and statement.startswith("INSERT INTO outbox_jobs"))
        ):
            # A real PostgreSQL statement failure on the same transaction/connection.
            connection.exec_driver_sql("SELECT 1 / 0")

    def fail_commit(session):
        if failure == "commit":
            session.connection().exec_driver_sql("SELECT 1 / 0")

    sa_event.listen(engine, "before_cursor_execute", fail_statement)
    sa_event.listen(sessions, "before_commit", fail_commit)
    try:
        with pytest.raises(IngestionError, match="INGESTION_UNAVAILABLE"):
            service.ingest(contexts[0], "key", body(event("a"), event("b")))
    finally:
        sa_event.remove(engine, "before_cursor_execute", fail_statement)
        sa_event.remove(sessions, "before_commit", fail_commit)
    assert counts(engine, contexts[0]) == (0, 0, 0)
    assert (
        service.ingest(contexts[0], "key", body(event("a"), event("b"))).response["accepted_count"]
        == 2
    )


def test_outbox_is_in_same_transaction_and_result_waits_for_commit(ingestion) -> None:
    engine, sessions, service, contexts = ingestion
    observations = []

    def before_commit(session):
        for model in (IngestionBatch, SecurityEvent, OutboxJob):
            assert (
                session.scalar(
                    select(func.count())
                    .select_from(model)
                    .where(model.organization_id == contexts[0].organization_id)
                )
                == 1
            )
        observations.append(counts(engine, contexts[0]))

    sa_event.listen(sessions, "before_commit", before_commit)
    try:
        service.ingest(contexts[0], "key", body(event()))
    finally:
        sa_event.remove(sessions, "before_commit", before_commit)
    assert observations == [(0, 0, 0)]
    assert counts(engine, contexts[0]) == (1, 1, 1)


@pytest.mark.parametrize("limit", ["body", "event", "count"])
def test_size_limit_failures_leave_no_partial_writes(ingestion, limit) -> None:
    engine, _, service, contexts = ingestion
    if limit == "body":
        wire = body(event()) + b" " * (1024 * 1024)
    elif limit == "event":
        wire = body(event("valid"), event("large", payload={"value": "a" * (256 * 1024)}))
    else:
        wire = body(*(event(str(i)) for i in range(101)))
    with pytest.raises(IngestionError, match="REQUEST_TOO_LARGE"):
        service.ingest(contexts[0], "key", wire)
    assert counts(engine, contexts[0]) == (0, 0, 0)


def test_acceptance_at_default_event_and_count_limits(ingestion) -> None:
    engine, _, service, contexts = ingestion
    item = event("large", payload={"value": ""})
    item["payload"]["value"] = "a" * (256 * 1024 - len(canonical_json(item)))
    service.ingest(contexts[0], "large", body(item))
    service.ingest(contexts[0], "many", body(*(event(str(i)) for i in range(100))))
    assert counts(engine, contexts[0]) == (2, 101, 2)


def test_connection_failure_is_safe_and_retryable(ingestion) -> None:
    engine, _, _, contexts = ingestion
    sessions = Mock(side_effect=OperationalError("connect", {"secret": "DO_NOT_ECHO"}, Exception()))
    service = IngestionService(sessions, max_attempts=5)
    with pytest.raises(IngestionError) as error:
        service.ingest(contexts[0], "key", body(event()))
    assert error.value.code == "INGESTION_UNAVAILABLE"
    assert "DO_NOT_ECHO" not in str(error.value)
    assert counts(engine, contexts[0]) == (0, 0, 0)


def test_retry_after_uncertain_commit_replays_durable_acceptance(ingestion) -> None:
    engine, sessions, service, contexts = ingestion

    def lost_acknowledgement(session):
        raise OperationalError("COMMIT acknowledgement lost", None, Exception())

    sa_event.listen(sessions, "after_commit", lost_acknowledgement)
    try:
        with pytest.raises(IngestionError, match="INGESTION_UNAVAILABLE"):
            service.ingest(contexts[0], "key", body(event()))
    finally:
        sa_event.remove(sessions, "after_commit", lost_acknowledgement)
    assert counts(engine, contexts[0]) == (1, 1, 1)
    replay = service.ingest(contexts[0], "key", body(event()))
    assert replay.replayed and replay.response["accepted_count"] == 1
    assert counts(engine, contexts[0]) == (1, 1, 1)
