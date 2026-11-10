# ADR-0003: Transactional outbox for ingestion-to-worker handoff

- **Status:** Proposed for team approval
- **Date:** 10 November 2026

## Context

An event batch must not be acknowledged and then silently lost before the worker processes it. A simple in-memory task queue is not durable across process failure.

## Decision

Persist security events, batch outcome and an outbox/processing record in one PostgreSQL transaction. A worker claims pending records in bounded batches, processes idempotently, and records retry/failure state. API acknowledgement happens only after commit.

## Consequences

- Durable handoff without operating a broker in the initial MVP.
- Requires careful claim/lease semantics, retry backoff, poison-message handling and idempotent side effects.
- Database load and queue lag must be measured; move to a broker only when justified.
