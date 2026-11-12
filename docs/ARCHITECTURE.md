# Sentinel Architecture

## 1. Product boundary

Sentinel is a security monitoring and incident investigation MVP. The initial end-to-end path is: authenticated source → batch ingestion → durable event storage → normalization → rule evaluation → alert with evidence → analyst incident workflow → evidence-grounded AI assistance.

## 2. Architecture style

Use a **modular monolith** with separately executed FastAPI and Python worker processes from one codebase. Do not introduce microservices, Kafka, Redis, Kubernetes, ClickHouse, or OpenSearch during the one-month MVP unless a measured requirement makes one essential.

```mermaid
flowchart TB
  S[Agents / cloud / server logs] --> G[HTTPS API]
  G --> A[FastAPI modular monolith]
  A --> I[Source authentication + tenant context]
  I --> V[Validate and accept event batch]
  V --> DB[(PostgreSQL)]
  DB --> O[Ingestion batch + outbox]
  O --> W[Python worker]
  W --> N[Normalize to agreed event schema]
  N --> D[Deterministic detection rules]
  D --> AL[Alerts + evidence references]
  AL --> IN[Incident workflow]
  A <--> UI[React + TypeScript analyst SPA]
  IN --> AI[AI evidence-pack explanation]
  AI --> UI
```

## 3. Contract references

The implementable relational design is in [DATA_MODEL.md](DATA_MODEL.md), and the source/event/batch API contract is in [API_CONTRACTS.md](API_CONTRACTS.md). The key trade-offs are recorded in [architecture decision records](decisions/). Those documents are the detailed implementation baseline for SNT-01 and SNT-05.

## 4. Backend boundaries

- **API layer:** HTTP parsing, validation, authentication dependencies, response contracts.
- **Domain modules:** identity, organizations, sources, ingestion, events, detection, alerts, incidents, audit.
- **Service layer:** business rules and transaction boundaries; routers stay thin.
- **Persistence:** SQLAlchemy 2 and PostgreSQL; Alembic owns schema evolution.
- **Worker:** claims durable pending work, processes bounded batches, retries safely, and records terminal failures.

The worker must not depend on a live HTTP request. Each request and worker unit of work owns its own SQLAlchemy session.

## 5. Tenant isolation

Every tenant-owned record carries `organization_id`. The backend derives organization context from the authenticated principal and verified membership, never from an untrusted client field alone. Add PostgreSQL RLS as defense in depth after the team agrees how transaction-local tenant context is set and tested. Cross-tenant negative tests are release-blocking.

Human users will authenticate through OIDC; the issuer/audience/signature/claims verifier is not implemented. Incident HTTP dependencies deny by default until real authentication and explicit authorization providers are connected. Security sources use separately managed source credentials with limited ingestion scope; store only a credential hash and show a newly created secret once. Enforce object-level authorization on every alert, incident, source, and event access.

## 6. Event pipeline

- Accept a bounded batch through the REST API.
- Validate source identity, payload shape, size, timestamp and supported event type.
- In one database transaction, persist accepted events, ingestion results and durable processing/outbox records.
- Acknowledge only after commit.
- Deduplicate on the agreed source-scoped event identity; reject the whole batch if any event is invalid.
- Worker claims work safely, normalizes the event, evaluates versioned rules and writes alerts/evidence idempotently.
- Preserve original payload and normalized representation, plus schema version and both occurrence/receipt timestamps.

Use a CloudEvents-inspired envelope and a deliberately limited OCSF-compatible set of event classes only after Fuad's event contract is agreed. Do not claim full CloudEvents or OCSF conformance without conformance tests.

## 7. Core data entities

Organizations; users; memberships; roles/permissions; security sources; source credentials; ingestion batches; security events; outbox jobs; detection rules and versions; alerts; alert evidence; incidents; incident-alert associations; incident activity; audit records.

Events are observations. Alerts are rule/detection outputs. Incidents are analyst workspaces that group related alerts. Keep these as separate records with explicit relationships.

## 8. Detection and AI

Rule-based, explainable detection is the MVP's source of truth. Each alert records the rule ID/version, match window, severity, explanation and evidence IDs. Alert grouping should be deterministic and reviewable.

AI receives only a bounded evidence pack with stable IDs. Its output separates observed facts, hypotheses, unknowns and suggested investigation steps; every factual claim cites evidence IDs. Validate citations server-side. Treat logs as attacker-controlled text to reduce prompt-injection risk. AI cannot change status, severity or verdict, and cannot run tools or take response actions in the MVP. Core workflows must work when the model is unavailable.

## 9. Frontend

React + TypeScript SPA. Initial MVP screens: Overview, Alert Queue, Incident Detail. Use TanStack Query for server state, Zustand only for shared transient UI state, URL parameters for shareable filters/sorting, and virtualized lists if event/alert volumes require them. Render event content as text; escape by default. Use SSE for one-way alert updates only if polling is inadequate; updates must not reorder a row beneath the analyst's cursor.

## 10. Reliability and operations

Start with Docker Compose and PostgreSQL. Use structured logs and request/correlation IDs. Health/readiness checks must distinguish API liveness from database readiness. Provide migrations, backup/restore instructions, rate and payload limits, bounded worker retries, dead-letter/failed-job visibility, and load tests. Production requires HTTPS, private database networking, managed secrets, backups/PITR, monitoring and least-privilege container/runtime settings.

## 11. Deferred decisions

Redis for measured caching/shared rate limits; RabbitMQ or managed queue if PostgreSQL-backed dispatch is insufficient; Kafka/Redpanda for high-volume replayable streaming; ClickHouse/OpenSearch for demonstrated analytical/search needs; object storage for archival; Kubernetes only when operations require orchestration.

## 12. Implementation and integration status

Persistence (11 tables), source credentials, atomic HTTP ingestion, Nginx ingress and PostgreSQL leased worker infrastructure are implemented. Incident transactions, version fencing and actor activity are implemented and tested with explicit test providers. The production handler registry is empty: accepted event_batch.process jobs wait without consuming attempts.

Fuad owns normalizer/detection/rule/alert persistence and the transactional alert-reference adapter. No production detection substitute exists. Human identity verification and approved authorization policy remain integration decisions; role names never imply grants. Ibrahim owns functional analyst screens and AI. RLS and generic audit persistence remain planned. See [ADR-007](decisions/ADR-007-incident-integration-boundaries.md), [handover](BACKEND_HANDOVER.md), and [operations](OPERATIONS.md) for verification and limits.
