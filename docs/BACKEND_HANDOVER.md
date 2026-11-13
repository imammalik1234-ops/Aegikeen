# Abdulmalik backend/platform handover

Assessment and implementation date: 13 November 2026 (UTC+08:00).
Feature branch: `feat/backend-handover`, based on `feat/4-sqlalchemy-alembic`.
PR #35 remains scoped to the original baseline; the handover PR targets that branch.
After #35 merges, retarget the stacked handover PR to main and review the resulting diff.
No issue is closed by this handover and nothing is merged automatically.

## Implemented contribution

- PostgreSQL 17 core persistence: organizations/users/memberships, sources/credentials,
  batches/events/outbox, stable named checks, unique keys and tenant composite FKs.
- Source credentials: one-time high-entropy secret, SHA-256 digest only, explicit expiry,
  issuance/verification/revocation and documented rotation; source/tenant/scope checks.
  Source management trusts an upstream authorized principal and rechecks membership.
- Strict six-field event contract, bounded atomic ingestion, canonical SHA-256 hashing,
  immutable replay responses, PostgreSQL conflict arbitration and event/outbox commit.
  Organization and source activity are rechecked inside acceptance, including an
  organization suspended after credential verification.
- Source-authenticated FastAPI adapter, bounded body reads, safe problems, request IDs,
  typed OpenAPI request/response contracts and redacted validation.
- Independent PostgreSQL worker with SKIP LOCKED, committed leases, fencing, expired
  lease recovery, bounded jittered retries, dead-letter transitions, graceful shutdown,
  database-disconnection recovery and transactional normalization effects.
- Incident-owned tables and reversible 0004 migration, alert reference interface,
  explicit authorization provider, assignment, acknowledgement, lifecycle transitions,
  notes/links, cursor listing, version fencing and actor-visible transactional history.
- Nginx body/concurrency/time limits, query-safe access logging, private API port,
  liveness/readiness, safe JSON request/job logs and operator queue counts/lag.
- Reconciled event/API/data-model/OpenAPI documentation, operations and restore runbook.

## Verification evidence

The original recovered backend passed 500 tests on Python 3.12 before changes.
Final local and CI acceptance results are recorded below and on the handover PR.
The dedicated core/incident/schema/migration run passed 188 tests before the final
operations tests and ingestion suspension regression were added.

PostgreSQL 17 dump/restore was actually exercised in WSL: fresh synthetic source
database, verified empty identity, migrations through 0004, custom-format pg_dump,
pg_restore into a different fresh DB, restored revision/organization and full
metadata comparison. Both disposable DBs were removed afterward. No development
database was migrated.

Docker is unavailable locally. The CI Compose job starts real Nginx/API/PostgreSQL,
checks private Uvicorn, 413 limits, request IDs, query-safe logging, worker readiness
and graceful shutdown, and performs an independent disposable backup/restore.
A configured CI job is not itself evidence of a passing run; use the actual PR checks.

Local acceptance results (PostgreSQL 17, isolated WSL test cluster):

| Gate | Python 3.12.16 | Python 3.13.18 |
|---|---|---|
| Full backend suite | 546 passed / 0 failed / 0 skipped | 546 passed / 0 failed / 0 skipped |
| Ruff lint | Passed | Passed |
| Formatting | Passed (82 files) | Passed (82 files) |
| In-memory Python compilation | Passed (80 files) | Passed (80 files) |
| Migration upgrade/downgrade/schema checks | Passed in full suite | Passed in full suite |
| HTTP, worker, incident, pipeline and operations tests | Passed in full suite | Passed in full suite |

Each run emitted one Starlette TestClient/httpx deprecation warning. No dependency
was added solely to silence it. deploy scripts additionally passed lint/format
and source compilation. git diff --check passed before committing.
CI acceptance: [run 43333573948](https://github.com/imammalik1234-ops/sentinel/actions/runs/43333573948)
passed all five jobs for code commit `75bc371fd4ced0caad69445c9db6a90c6df1de3d`:
Python 3.12 and 3.13 backend suites, Windows configuration (22 passed / 0 failed /
0 skipped), frontend scaffold build, and real Docker Compose acceptance.
Both backend suites passed all 546 tests with 0 failures/skips.

The Compose job actually validated Nginx syntax, private Uvicorn host bindings,
413/request IDs, body timeout, query-safe logs, DB/worker connectivity,
handler_ready=false, graceful worker shutdown, and fresh database migration plus
custom-format backup/restore. The first run exposed an unreliable `compose port`
output assumption in the verifier; the follow-up inspects actual Docker host
bindings. No application publication policy changed. This document-only follow-up
records the successful code run. A subsequent configuration follow-up forwards
optional ingestion limits through Compose and adds a real container override check;
the PR checks show the latest HEAD result.

## GitHub issue matrix

GitHub status was read directly from the private repository during this assignment.
All listed issues are open except #3 (closed). Status checkboxes in issue bodies
were not edited. Review/merge remains required even when local criteria pass.

| Issue / title | GitHub state | Evidence / criteria addressed | Remaining gate |
|---|---|---|---|
| #2 Backend FastAPI scaffold | Open | app startup, modular routes, live endpoint; test_health and real HTTP tests | Teammate review |
| #3 PostgreSQL and Docker Compose | Closed | PostgreSQL volume, dependencies, health checks; Nginx public entry; examples only in Git | Runtime Compose passed; closed status retained |
| #4 SQLAlchemy and Alembic baseline | Open | shared metadata/session lifecycle, empty baseline, disposable upgrade/downgrade/schema checks; test_database/test_migrations | PR #35 review/merge; latest existing #35 CI was successful |
| #5 Initial tenant ERD and architecture decisions | Open | DATA_MODEL, ARCHITECTURE, ADRs 001?007 describe ownership/constraints/tradeoffs | Fuad/Ibrahim dependent-contract reviews not verified |
| #10 Organization and membership model | Open | schema, tenant-scoped reads/writes, active membership and current-role binding checks | Verified human OIDC and approved authorization policy; no inferred role grants |
| #11 Source credential lifecycle | Open | test_source_credentials, test_source_credential_validation and HTTP revoked/scope/state rejection | Trusted upstream source-management authorization adapter; service boundary implemented |
| #12 Batch event ingestion endpoint | Open | test_ingestion_validation/service/http_ingestion cover limits, atomic commit/rollback and response/replay | CI passed; review remains; no normalization implied by HTTP 202 |
| #13 Idempotency and transactional outbox | Open | concurrent retry tests, unique event/job identities, recovery/fencing, effects+completion transaction | Production detection/alert-side idempotency awaits Fuad |
| #17 Worker dispatcher and retry handling | Open | test_outbox_worker, test_worker_configuration, test_pipeline_e2e, real worker process shutdown | Production handler intentionally absent; infrastructure verified independently |
| #20 Incident lifecycle API and activity history | Open | test_incidents: alert references, assignments, acknowledge/resolve/close/reopen, notes, cross-tenant denial, concurrency/audit rollback | Human identity/policy provider, Fuad alert adapter and composite alert FK before enabling production creation |
| #24 Tenant isolation and security acceptance suite | Open | cross-tenant guessed UUID/assignment, revoked credentials, grants/role binding, default-provider denial, logging/error redaction | Product-wide human policy/OIDC and alert integration; RLS not enabled and not claimed |
| #27 Observability and worker failure visibility | Open | request/job IDs, JSON logs, live vs ready, queue status counts/lag, documented DB/worker failure states; test_operations | Real Compose acceptance passed; teammate review remains |
| #29 Deployment, backup and restore runbook | Open | OPERATIONS, real local PG17 backup/restore rehearsal, isolated Compose restore verifier | Clean Compose/restore CI passed; deployment-owner scheduling, retention, encrypted/off-host backups and production approval remain |

Relevant delivery: PR #35 for the baseline; stacked handover PR for the accumulated
backend/platform contribution and incident implementation. The handover PR description
records its exact commits and actual CI run link.

## Integration boundaries

**Fuad:** Supply versioned normalizer/detection processor, deterministic rules,
severity, alert/evidence persistence and retry-safe fingerprints (initial 15-minute
window). Extend the worker effect boundary with real alert models and tests.
Implement AlertReader in the incident transaction, scope/lock alert references and
add/validate the composite incident-alert FK before enabling it. Original wire
event order is not retained; any requirement for it needs a data-model decision.

**Human identity/policy:** No approved role-permission mapping exists. Implement
issuer/audience/signature/claims verification separately from authorization.
Connect IncidentAuthorizationProvider to approved policy and verified membership.
Do not treat constructors, user IDs, headers or booleans as authorization.
Source-management principals are trusted upstream grants; no roles imply them.

**Ibrahim:** Functional frontend, incident API integration and AI investigation.
No frontend code or AI substitute was implemented here. AI cannot modify
severity/status, make the analyst verdict, or run response actions.

## Operational handover

See [OPERATIONS](OPERATIONS.md) for variables, root dotenv resolution, setup,
migration/startup commands, worker configuration, testing, failure diagnosis,
backup/restore and rollback. See [INCIDENT_API](INCIDENT_API.md) for HTTP bodies,
versions, state transitions and errors.

Important limits: human routes deny by default; production event handler absent;
no automatic dead-letter redrive; no RLS; no general audit service; local Compose
uses HTTP and published development DB/frontend ports; production TLS, private
networking, managed secrets, backup scheduling and deployment acceptance remain.
The manual runbook is not a claim that a production scheduler was installed.

The verified recovery archive and both pager artifacts were preserved. Pager
artifacts are excluded from all commits; .env, environments, caches and build output
are excluded. The final report records integrity hashes and final Git state.
