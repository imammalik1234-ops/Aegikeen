# Sentinel — 30-Day Delivery Plan

**Delivery window:** 10 November–9 December 2026 (Malaysia time)  
**Team:** 3 contributors  
**Cadence:** Four weekly sprints, daily async check-in, weekly integrated demo.

## 1. MVP objective

Deliver a working, demonstrable security monitoring workflow: an organization registers a source, the source submits a batch, Sentinel stores and normalizes events, detection rules create evidence-backed alerts, analysts investigate incidents, and AI produces a cited explanation without taking actions or making the final verdict.

## 2. Scope commitments

### Must ship

- Multi-tenant organization/membership model with server-side authorization and cross-tenant tests.
- Separate human-user and security-source authentication paths (OIDC integration for human identity; scoped source credentials for ingestion).
- Batch event ingestion with validation, deduplication, durable handoff and retry-safe processing.
- A small agreed event schema and at least three useful deterministic rules (five is the target if quality permits).
- Alert evidence, alert queue and incident lifecycle with activity history.
- Overview, Alert Queue and Incident Detail screens.
- AI evidence-pack summary with citation checks, explicit unknowns and analyst approval; no autonomous actions.
- Docker Compose, CI, documented setup, security checks and a recorded/live demo.

### Explicitly out of scope for this month

- Microservices, Kubernetes, Kafka, production-grade multi-region HA.
- Full OCSF implementation or broad vendor-integration catalog.
- Autonomous response actions (blocking IPs, disabling accounts, executing commands).
- A general-purpose ML anomaly-detection platform. Keep ML experimental unless the deterministic pipeline is complete and evaluated.
- Complex billing, customer self-service onboarding, mobile app and enterprise compliance certification.

## 3. Roles and ownership

| Owner | Primary responsibility | Accountable deliverables |
|---|---|---|
| Abdulmalik | Backend architecture & platform engineering | Repository, API, database, tenant isolation, source auth, ingestion persistence/outbox, worker foundation, Docker, CI, deployment |
| Fuad | Security detection & event intelligence | Event contract, normalization, first detection rules, alert grouping logic, attack simulations, datasets and evaluation |
| Ibrahim | Frontend, AI investigation & product experience | React/TypeScript shell, overview/queue/incident screens, API integration, evidence-pack UX, AI output validation UX |

All contributors participate in API/schema reviews, integration and demo preparation. Each PR needs one reviewer other than its author.

## 4. Week-by-week timeline

### Sprint 1 — Foundation and contracts (10–16 November)

**Goal:** Repository and development environment work; agree the contracts that unblock parallel implementation.

- Abdulmalik: FastAPI app, PostgreSQL Compose service, SQLAlchemy/Alembic setup, config/secrets pattern, CI, organization/user/source ERD draft.
- Fuad: event envelope and first event classes; define three initial simulated scenarios; propose at least five rules with inputs, thresholds, rationale and expected evidence.
- Ibrahim: design tokens, navigation shell and wireframes for Overview, Alert Queue and Incident Detail; define frontend API types strategy.
- Team: agree OpenAPI ownership, event schema v1, IDs/timestamps/severity/status conventions, acceptance criteria and demo dataset format.

**Exit criteria (16 Nov):** fresh clone starts with documented commands; CI passes; initial database migration runs; event/API contracts reviewed; frontend shell builds; no unresolved ownership ambiguity.

### Sprint 2 — Identity, tenancy and ingestion (17–23 November)

**Goal:** Security source can send an event batch and see a durable accepted response.

- Abdulmalik: organization/membership/source models; server-side tenant context; source credential hashing/rotation/revocation; ingestion endpoint; atomic event + outbox transaction; idempotency constraints; tenant negative tests.
- Fuad: event validation and normalizer mapping; synthetic event generator and golden test fixtures.
- Ibrahim: connect source/ingestion health states into UI; implement Event Explorer only if core MVP screens remain on track; wire API client and error states.
- Team: define partial-batch response semantics and load-test starting profile.

**Exit criteria (23 Nov):** source authentication works; valid batches persist; duplicate retries do not duplicate accepted events; invalid events are explained; organization A cannot retrieve organization B's data; worker can claim an outbox item in an integration test.

### Sprint 3 — Detection, alerts, incidents and AI (24–30 November)

**Goal:** End-to-end detection and analyst investigation workflow.

- Abdulmalik: worker dispatcher, retry/backoff, processing status, audit events for sensitive changes, alert/incident API contracts.
- Fuad: implement and tune deterministic rules; store rule version and evidence IDs; correlate alerts into incidents; evaluate false positives against labelled scenarios.
- Ibrahim: complete Overview, Alert Queue and Incident Detail; incident timeline, evidence links and analyst actions; implement AI evidence-pack view and citation display.
- Team: integrate a model provider only if evidence-grounding and citation verification are testable; otherwise deliver a deterministic mock/provider interface and clearly mark AI as demo-limited.

**Exit criteria (30 Nov):** at least three deterministic rules produce reproducible alerts; alerts link to source events; analyst can acknowledge/assign/resolve an incident; AI output separates observed facts/hypotheses/unknowns and cites valid evidence IDs; system works without AI.

### Sprint 4 — Integration, hardening and release (1–7 December)

**Goal:** Stabilize; stop feature expansion.

- Abdulmalik: threat-model review, RLS verification (if enabled), API limits, structured logs, readiness checks, backup/restore guide, production deployment checklist.
- Fuad: run simulated scenarios, false-positive evaluation, rule regression tests, document datasets and limitations.
- Ibrahim: usability pass, keyboard/accessibility checks, empty/loading/degraded states, prevent live updates from moving rows under the cursor, verify AI prompt-injection corpus.
- Team: cross-tenant and authorization tests, batch-load test, failure/retry test, demo rehearsal.

**Exit criteria (7 Dec):** feature freeze; release candidate passes CI and acceptance suite; no critical/high unresolved security defects; runbook and demo script complete.

### Final delivery (8–9 December)

- 8 Dec: fix release-blocking defects only; rehearse from a clean environment; tag `v0.1.0-rc1` or `v0.1.0` when acceptance criteria are met.
- 9 Dec: final demonstration, architecture walkthrough, test/evaluation report, known limitations and next-phase roadmap.

## 5. Daily and weekly workflow

### Daily async check-in (5–10 minutes per person)

Each contributor posts:
1. Completed since last update.
2. Planned next.
3. Blocker or decision needed.
4. PR/issue links.

### Weekly cadence

- Monday: sprint goal and task commitment.
- Wednesday: integration checkpoint; resolve contract drift.
- Friday/Sunday: integrated demo and acceptance review (adjust for availability).
- Every sprint ends with a working build, not just merged code.

## 6. Definition of done

A ticket is done when acceptance criteria are met, tests are added, lint/type checks pass, docs/contracts are updated, tenant/security implications are covered, a different contributor reviews the PR, and the change is merged to `main`.

## 7. Release-blocking acceptance tests

- Unauthorized or revoked source credential cannot ingest.
- Replayed batch/event does not create duplicate records or alert side effects.
- Cross-tenant reads/writes are denied, including by guessing UUIDs.
- Invalid/oversized batch is rejected or reported according to contract.
- Worker crash/retry does not lose accepted work or duplicate side effects.
- Alert records its detection rule version and evidence references.
- Incident changes create activity history; concurrent edits do not silently overwrite each other.
- AI claims cite real evidence IDs; unsupported claims are rejected/flagged; prompt-injection strings in logs do not trigger tools or actions.
- Dashboard clearly indicates stale/disconnected/degraded states.
- Backup restore and clean deployment procedure are documented.

## 8. Risk controls

| Risk | Control |
|---|---|
| Scope grows beyond 30 days | Protect must-ship list; cut integrations and advanced AI before core pipeline |
| Teams integrate late | Agree event/API contracts in Sprint 1; integrate every sprint |
| Tenant leakage | Tenant context is server-derived; negative tests are release blockers |
| Duplicate or lost processing | Atomic outbox, idempotent consumer, retry tests |
| Noisy detection | Rule-specific labelled scenarios and false-positive review |
| AI hallucination/prompt injection | Bounded evidence pack, citation validation, no tools/actions, human verdict |
| Demo depends on internet/provider | Synthetic dataset and deterministic fallback mode |
