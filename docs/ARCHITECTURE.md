# Sentinel Architecture

## 1. Product boundary

Sentinel is a security monitoring and incident investigation MVP. The initial end-to-end path is: authenticated source → batch ingestion → durable event storage → normalization → rule evaluation → alert with evidence → analyst incident workflow → evidence-grounded AI assistance.

For the visual system design, trust boundaries, sequence diagrams, ERD and deployment view, see [DIAGRAMS.md](DIAGRAMS.md). The proposed AI-specific design and model research is in [AI_ARCHITECTURE.md](AI_ARCHITECTURE.md).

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

## 3. Backend boundaries

- **API layer:** HTTP parsing, validation, authentication dependencies, response contracts.
- **Domain modules:** identity, organizations, sources, ingestion, events, detection, alerts, incidents, audit.
- **Service layer:** business rules and transaction boundaries; routers stay thin.
- **Persistence:** SQLAlchemy 2 and PostgreSQL; Alembic owns schema evolution.
- **Worker:** claims durable pending work, processes bounded batches, retries safely, and records terminal failures.

The worker must not depend on a live HTTP request. Each request and worker unit of work owns its own SQLAlchemy session.

## 4. Tenant isolation

Every tenant-owned record carries `organization_id`. The backend derives organization context from the authenticated principal and verified membership, never from an untrusted client field alone. Add PostgreSQL RLS as defense in depth after the team agrees how transaction-local tenant context is set and tested. Cross-tenant negative tests are release-blocking.

Human users authenticate through OIDC. Security sources use separately managed source credentials with limited ingestion scope; store only a credential hash and show a newly created secret once. Enforce object-level authorization on every alert, incident, source, and event access.

## 5. Event pipeline

- Accept a bounded batch through the REST API.
- Validate source identity, payload shape, size, timestamp and supported event type.
- In one database transaction, persist accepted events, ingestion results and durable processing/outbox records.
- Acknowledge only after commit.
- Deduplicate on the agreed source-scoped event identity; document behavior for partial invalid batches.
- Worker claims work safely, normalizes the event, evaluates versioned rules and writes alerts/evidence idempotently.
- Preserve original payload and normalized representation, plus schema version and both occurrence/receipt timestamps.

Use a CloudEvents-inspired envelope and a deliberately limited OCSF-compatible set of event classes only after Fuad's event contract is agreed. Do not claim full CloudEvents or OCSF conformance without conformance tests.

## 6. Core data entities

Organizations; users; memberships; roles/permissions; security sources; source credentials; ingestion batches; security events; outbox jobs; detection rules and versions; alerts; alert evidence; incidents; incident-alert associations; incident activity; audit records; AI investigation runs; AI run evidence references.

Events are observations. Alerts are rule/detection outputs. Incidents are analyst workspaces that group related alerts. AI investigation runs are advisory artefacts and do not overwrite the incident's canonical history.

## 7. Detection and AI

Rule-based, explainable detection is Sentinel's source of truth. Each alert records the rule ID/version, match window, severity, explanation and evidence IDs. Alert grouping should be deterministic and reviewable.

The proposed AI investigation service receives only a bounded evidence pack that has already passed server-side authorization, tenant scoping, field allow-listing, redaction and size limits. Its output separates observations, hypotheses, unknowns and suggested investigation steps; every factual claim cites stable evidence IDs. The backend validates schema and citations before display. Treat logs as attacker-controlled text. The model has no direct database access, tools or response-action capability in the MVP.

The AI architecture is a **proposal for team approval**, not an implemented capability. See [AI_ARCHITECTURE.md](AI_ARCHITECTURE.md) for provider/model comparison, data handling, security controls and evaluation gates. Core alert and incident workflows must work if the model provider is unavailable.

## 8. Frontend

React + TypeScript SPA. Initial MVP screens: Overview, Alert Queue, Incident Detail and AI Investigation. Use TanStack Query for server state, Zustand only for shared transient UI state, URL parameters for shareable filters/sorting, and virtualized lists if event/alert volumes require them. Render event content as text; escape by default. Use SSE for one-way alert updates only if polling is inadequate; updates must not reorder a row beneath the analyst's cursor.

## 9. Reliability and operations

Start with Docker Compose and PostgreSQL. Use structured logs and request/correlation IDs. Health/readiness checks must distinguish API liveness from database readiness. Provide migrations, backup/restore instructions, rate and payload limits, bounded worker retries, dead-letter/failed-job visibility, and load tests. Production requires HTTPS, private database networking, managed secrets, backups/PITR, monitoring and least-privilege container/runtime settings.

## 10. Deferred decisions

Redis for measured caching/shared rate limits; RabbitMQ or managed queue if PostgreSQL-backed dispatch is insufficient; Kafka/Redpanda for high-volume replayable streaming; ClickHouse/OpenSearch for demonstrated analytical/search needs; object storage for archival; vector retrieval for a measured cross-incident similarity use case; Kubernetes only when operations require orchestration.
