# ADR-005: Store statuses as checked strings

**Status:** Accepted for MVP  
**Date:** 12 November 2026  
**Owners:** Backend/platform

## Context

PostgreSQL native enum types require deliberate migration operations for value additions/renames and can complicate downgrade behavior. Sentinel has several workflow state sets that may evolve during MVP learning.

## Decision

Use bounded `VARCHAR` values plus named SQL `CHECK` constraints for roles, statuses, severities, event classes and actor types. Represent values in application-owned enums/literals and validate them at API/domain boundaries. Name every check constraint explicitly so SQLAlchemy's metadata naming convention remains deterministic.

## Consequences

- Alembic migrations can add/drop or replace named constraints explicitly.
- Application and database validation remain aligned through tests.
- A value addition requires code, schema and contract changes together.
- Database columns remain ordinary strings, which requires application code to validate before writes.

## Rejected alternative

PostgreSQL native enums are not needed for the MVP and create extra DDL lifecycle work without a demonstrated benefit.
