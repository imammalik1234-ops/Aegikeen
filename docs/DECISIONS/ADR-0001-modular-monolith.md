# ADR-0001: Modular monolith with an independent worker

- **Status:** Proposed for team approval
- **Date:** 10 November 2026

## Context

Sentinel has three developers and a one-month MVP deadline. It needs distinct identity, tenant, ingestion, detection, alert, incident and audit capabilities, but not independent deployment and scaling for each capability yet.

## Decision

Use one Python codebase organized into explicit business modules. Run FastAPI API and background worker as separate processes/containers from the same image/codebase. PostgreSQL is the system of record and initial durable processing handoff.

## Consequences

- Lower operational and deployment overhead.
- Module boundaries and service interfaces make future extraction possible.
- API and worker can scale independently.
- Teams must avoid circular imports and shared mutable domain internals.
- PostgreSQL-backed dispatch must be tested for locks, retries, lag and throughput before increasing workload.

## Revisit when

A module has independent scaling/deployment needs or measured contention/availability constraints justify extraction.
