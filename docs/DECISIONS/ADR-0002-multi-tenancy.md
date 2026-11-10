# ADR-0002: Shared PostgreSQL database with tenant-scoped records

- **Status:** Proposed for team approval
- **Date:** 10 November 2026

## Decision

Use a shared PostgreSQL database and schema for the MVP. Every tenant-owned table carries `organization_id`. The backend derives tenant context from authenticated membership, applies tenant filters in services/queries, and adds PostgreSQL Row-Level Security as defense in depth once transaction-local context and connection-pool behavior are tested.

## Consequences

- Cost-efficient and simple to operate for the MVP.
- Cross-tenant isolation depends on correct server-side scoping and database policy tests.
- Database policies must be tested with pooled connections and transaction boundaries.
- Database owner/superuser roles can bypass RLS; application runtime must use a restricted role.

## Revisit when

Customer contractual/regulatory requirements or threat model require stronger isolation such as separate schemas, databases or accounts.
