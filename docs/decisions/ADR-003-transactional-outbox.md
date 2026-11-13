# ADR-003: PostgreSQL transactional outbox

**Status:** Accepted for MVP  
**Date:** 12 November 2026  
**Owners:** Backend/platform

## Context

The API must not acknowledge an event batch and then lose its processing work if the process crashes. An in-memory task queue or a separate database transaction can create a gap between durable event storage and job scheduling.

## Decision

Use PostgreSQL as both the durable event store and initial work queue.

- Insert the ingestion batch, newly accepted events and one `event_batch.process` outbox job in one database transaction.
- Return 202 only after commit.
- The worker claims pending jobs with `FOR UPDATE SKIP LOCKED` and a bounded lease.
- A worker processes each unit of work in its own SQLAlchemy session and transaction.
- Detection and alert/evidence writes are idempotent.
- Retryable failures return to pending with bounded exponential backoff and jitter.
- Exhausted jobs move to `dead_letter`; the batch becomes failed and the failure is visible to operators.
- A worker may reclaim an expired lease after a crash.
- Outbox payloads carry references (organization, batch, source), not copies of raw event data.

## Consequences

The MVP avoids Redis, Celery, Kafka or a second queue service. PostgreSQL contention and throughput must be measured during load testing. A separate broker is a future decision only if database-backed dispatch demonstrably fails the workload.

## Rejected alternatives

- In-memory background tasks: lost on process restart and not durable.
- Publish to a broker before committing events: a worker may observe missing records.
- Publish after commit without an outbox: a crash between commit and publish loses work.

## Acceptance checks

- Failure before commit produces neither accepted batch nor outbox job.
- Failure after commit leaves both records durable.
- Concurrent workers do not claim the same unexpired job.
- Expired leases are reclaimable.
- Reprocessing does not duplicate normalized or detection side effects.
- Retry exhaustion creates a visible dead-letter state.
