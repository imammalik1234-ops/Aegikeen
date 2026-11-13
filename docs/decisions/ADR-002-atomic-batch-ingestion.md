# ADR-002: Atomic batch validation and idempotency

**Status:** Accepted for MVP  
**Date:** 12 November 2026  
**Owners:** Backend/platform and event intelligence

## Context

Security sources retry requests after timeouts and connection failures. A sender must know whether a batch was durably accepted and must not create duplicate events when it retries. Partial commits within a batch complicate retries and can leave downstream processing in inconsistent states.

## Decision

V1 batch ingestion uses **all-or-nothing request validation** and two levels of idempotency.

1. Validate the entire envelope and every event before database writes. Schema, unsupported-type and duplicate-within-request validation errors return 422 and write nothing. Body, serialized-event, payload or batch-count size-limit failures use 413 `REQUEST_TOO_LARGE`, consistent with `API_CONTRACTS.md`.
2. Require an `Idempotency-Key`, unique within `(organization_id, source_id)`.
3. Hash the canonical validated request. Same key/same hash replays the exact stored response and batch ID. Same key/different hash returns 409.
4. Identify an event by `(organization_id, source_id, external_event_id)`.
5. Same event ID/same canonical event hash is a duplicate. Same event ID/different hash returns 409 and rolls back the whole batch.
6. A batch that inserts one or more new events and its outbox job commit atomically. A batch containing only exact event duplicates is recorded as duplicate and creates no outbox work.
7. Return 202 when new events are durably accepted; return 200 when all events were already present as exact duplicates.

## Consequences

- No partial event acceptance in v1; one invalid item rejects the full request.
- The response can give indexed validation details without persisting partially accepted data.
- The batch response snapshot is stored for deterministic idempotency replay.
- Database unique constraints, not pre-insert SELECT checks alone, resolve concurrent retries.
- A changed payload under an existing external ID is surfaced as a conflict rather than silently overwriting history.

## Rejected alternatives

- Partial acceptance with 207/mixed results: deferred because it increases sender and worker complexity in the MVP.
- Relying only on the HTTP idempotency key: does not prevent the same event being resubmitted in another batch.
- Silently updating an existing event on external ID reuse: would mutate historical evidence.

## Acceptance checks

- Exact retry returns the same batch and response without extra events or outbox jobs.
- Same idempotency key with a different body returns 409.
- Same external event ID with the same hash is treated as duplicate.
- Same external event ID with a changed hash rejects the whole batch.
- Any schema-invalid event rejects the complete batch with no persisted event or outbox row.
