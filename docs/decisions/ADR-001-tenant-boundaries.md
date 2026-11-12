# ADR-001: Tenant boundaries and composite keys

**Status:** Accepted for MVP  
**Date:** 12 November 2026  
**Owners:** Backend/platform

## Context

Sentinel is multi-tenant from its first persisted domain record. Every source, event, alert, incident and investigation must belong to exactly one organization. A service-layer filtering bug must not allow a child row in one tenant to reference a parent row in another tenant.

UUIDs make identifiers difficult to guess but are not an authorization control.

## Decision

- Every tenant-owned table has a non-null `organization_id`.
- Tenant-owned parents expose a unique candidate key `(organization_id, id)`.
- Relationships between tenant-owned records use composite foreign keys that include `organization_id`.
- Membership uses primary key `(organization_id, user_id)`; a user's OIDC identity remains global and issuer-scoped.
- Assignment and user-actor references point through the same-organization membership key.
- Application queries still scope by server-derived organization context.
- RLS is deferred until transaction-local tenant context and connection-pool isolation have dedicated tests.

## Consequences

**Benefits:** cross-tenant references are rejected by PostgreSQL; the ERD makes ownership explicit; service tests can assert tenant boundaries.

**Costs:** child foreign keys and ORM relationships are more verbose; all composite relationships must include the organization key; migrations require careful constraint naming.

## Rejected alternatives

- UUID-only foreign keys plus application filters: insufficient defense against a missed tenant filter.
- Client-supplied organization IDs as authority: not trusted.
- Immediate RLS without a tested context-propagation design: risks connection-pool tenant leakage and hidden fail-open behavior.

## Acceptance checks

- Negative tests attempt cross-organization source, batch, event, alert, incident and AI-evidence links.
- Membership and assignment checks reject users who are not active members of the target organization.
