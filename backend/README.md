# Sentinel backend

FastAPI API and Python worker. Domain modules are under `app/modules`; shared infrastructure is under `app/core` and `app/db`.

The HTTP API exposes `GET /api/v1/health/live` and authenticated
`POST /api/v1/events/batch`. Batch acceptance persists events and outbox work;
the independent worker claims and transitions that work.

## HTTP ingestion adapter

`POST /api/v1/events/batch` requires `Authorization: Bearer <source-secret>`,
`Content-Type: application/json` (optional media-type parameters are accepted), and
`Idempotency-Key`. The authentication dependency calls the source credential service
on every request and requires `events:ingest`. Only its verified organization,
source and credential context reaches the ingestion service. Body fields and
arbitrary tenant headers never supply ownership.

The route reads ASGI body frames incrementally, retaining at most the configured
body limit (initially 1 MiB). A valid oversized Content-Length is rejected before
reading; absent, invalid, duplicate or understated lengths cannot bypass the byte
counter. Reading stops at the first frame that exceeds the limit. Configure
`INGESTION_MAX_BODY_BYTES`, `INGESTION_MAX_EVENT_BYTES`, `INGESTION_MAX_PAYLOAD_BYTES`
and `INGESTION_MAX_EVENTS` to lower the fixed v1 ceilings (1 MiB, 256 KiB, 256 KiB,
and 100 respectively). A higher value fails configuration validation at startup.
The same limits are passed to the existing service; event validation and hashing
are not duplicated.

Compose exposes Nginx on host port 8000. The API port 8000 is reachable only on the
Compose network. Nginx buffers request bodies, enforces a 1 MiB body limit, uses a
30-second body-read timeout, and allows at most 10 concurrent requests per client
IP. These are initial deployment settings, not API contract guarantees. Its access
log records the URI path without query arguments; request-line error logging is
suppressed. Uvicorn access logging is disabled. Nginx replaces incoming
`X-Request-ID` before proxying. FastAPI still generates its own response UUID;
Nginx-generated 413 and 503 problems use a separate 32-character hexadecimal
ingress ID consistently in the header and body. This Compose setup serves local
HTTP; production must terminate HTTPS before source credentials reach this ingress,
as required by the architecture.

Credential verification owns its existing read transaction. Acceptance then calls
the existing ingestion service in a thread pool; that service owns the single
batch/events/outbox transaction and commits before the HTTP response is returned.
New acceptance returns 202, all duplicates return 200, and exact retries retain the
original response and status with `Idempotent-Replay: true`.

A pure ASGI boundary generates a fresh server UUID in `X-Request-ID` for every
FastAPI response. Documented application errors use the standard problem envelope; missing
or unsupported media types return 415 `UNSUPPORTED_MEDIA_TYPE`, unexpected failures
return fixed 500 `INTERNAL_ERROR` details, and storage failures retain 503
`INGESTION_UNAVAILABLE`. No exception messages or raw request data are logged by
the adapter. It does not log Authorization headers or source secrets. An upstream
limiter may raise `UpstreamRateLimited(retry_after=<nonnegative seconds>)` to produce
429 with `Retry-After`; no limiter or rate-limit policy is installed here.

`OUTBOX_MAX_ATTEMPTS` is a required positive integer setting with no default.
Configuration import/startup fails if it is missing, blank, invalid, zero or
negative. Set it explicitly in the environment or root `.env`; the blank entry in
`.env.example` intentionally requires a deployment decision. Compose forwards it
to both Python processes. The API passes it explicitly to `IngestionService`.

## Outbox worker

The worker is `python -m app.workers.runner`. It uses PostgreSQL as the durable
queue, claims one eligible row with `FOR UPDATE SKIP LOCKED`, and commits its lease
and incremented attempt count before invoking a handler. Each handler runs in a
separate SQLAlchemy transaction with tenant-scoped batch/event reads. Completion,
handler database effects, and the batch `processed` state commit together.
The handler receives a frozen `BatchWork` with job, organization, batch, source,
attempt and detached event records. Each event includes its persisted envelope,
UTC timestamps and original payload. Events are read in deterministic event-UUID
order; the original wire order is not stored. The handler receives `BatchEffects`,
not a database session or ORM objects. `set_normalized(event_id, payload)` only
writes normalization for an event in that batch and organization. Completion
requires every event to have a durable normalization write and an exact processed
count; a placeholder success result is rejected. Failed or fenced transactions
roll those writes back. The current boundary does not permit alert writes.
The job ID, attempt number, unique worker ID, and lease expiry fence completion or
failure updates. Expired leases can be reclaimed; a stale worker cannot update a
later owner's state. A worker crash may cause the same handler to run again, so
handlers must be idempotent and avoid unguarded external side effects.

`OUTBOX_LEASE_SECONDS`, `OUTBOX_RETRY_BASE_SECONDS`,
`OUTBOX_RETRY_CAP_SECONDS`, and `OUTBOX_POLL_SECONDS` are required positive
integers with no application defaults. The cap must be at least the base. Retry
delay uses bounded exponential backoff with equal jitter. The approved Compose
values are a 60-second lease, 1-second initial backoff, and 300-second cap.
A transient failure returns a job to `pending`; a permanent failure or exhausted attempts moves it
to `dead_letter` and marks the batch `failed`. Error codes are fixed identifiers;
exception messages, payloads, and credential material are never logged. Query
`outbox_jobs` by `status = 'dead_letter'` and inspect `last_error_code`,
`last_error_at`, `attempts`, and `max_attempts` for terminal failures. There is
no automatic redrive policy in the current contract.

The `event_batch.process` detection handler has not been supplied. The production
registry is intentionally empty. Pending `event_batch.process` jobs remain pending
without consuming attempts until the handler is deployed. An expired processing
lease also waits without a new attempt and becomes reclaimable when the handler
arrives. Unknown job types are quarantined as permanent failures. The health
command reports handler readiness.
Fuad's processor must supply a versioned rule-evaluation contract, deterministic
severity, tenant-scoped alert/evidence persistence, and an idempotent fingerprint
for the documented 15-minute window before production registration. The alert
effect boundary must be extended and tested against real alert models when those
models arrive; no test handler is registered in production. If rule evaluation
requires original HTTP event order, the current schema cannot reconstruct it and
the requirement needs an explicit data-model decision. `EVENT_CONTRACT.md`, the accepted ingestion API and JSON/OpenAPI schemas now share the strict source event envelope; clients do not supply authoritative severity or tenant identity.
Compose puts the worker behind the `processing` profile so it
does not start with the HTTP stack. Register the tenant-scoped, idempotent Fuad
processor before enabling that profile. The separate `health` command checks a
fresh process heartbeat, PostgreSQL connectivity, and read/lock access to eligible
queue rows without claiming a job. Compose runs it as the worker healthcheck.
The Compose shutdown grace period is 70 seconds for the example 60-second lease;
increase it if the configured lease is longer. A forcibly stopped handler leaves
its claimed job recoverable after lease expiry.

The HTTP integration tests use disposable PostgreSQL 17 databases and cover
authentication states, trusted ownership, replay/conflicts/duplicates, boundaries,
multi-frame streams without trustworthy length headers, concurrent retries,
outbox/commit rollback, error redaction and response contracts. Run targeted tests
with `pytest tests/test_http_ingestion.py tests/test_configuration.py` before the
full backend suite.

## Database and migrations

From the repository root, start the existing PostgreSQL 17 Compose service:

```powershell
$env:OUTBOX_MAX_ATTEMPTS = '5' # Explicit example local policy; choose for your deployment.
docker compose up -d --wait db
$env:DATABASE_URL = 'postgresql+psycopg://sentinel:change-me-local-only@localhost:5432/sentinel'
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e './backend[dev]'
cd backend
alembic upgrade head
alembic current
```

On Unix, activate with `source .venv/bin/activate` before entering `backend`.
The canonical dotenv file is `.env` at the repository root, next to `.env.example`
and `compose.yaml`. Application settings resolve that path from the configuration
module, use UTF-8, and never load `backend/.env`. This is independent of the current
working directory. OS environment variables override dotenv values for both the
application and Alembic. Use environment-provided credentials outside local development.

The example above sets `DATABASE_URL` for host-side commands. The root `.env.example`
uses hostname `db` for containers; host-side commands use `localhost` with the
published port 5432. Adjust the example URL if Compose credentials or ports differ.
On Unix, use `export DATABASE_URL='postgresql+psycopg://sentinel:change-me-local-only@localhost:5432/sentinel'`.

From `backend`, migration commands are:

```powershell
alembic revision --autogenerate -m "describe schema change"
alembic upgrade head
alembic downgrade -1
alembic upgrade head
alembic upgrade head --sql
alembic downgrade 0001_baseline:base --sql
```

From the repository root, use `alembic -c backend/alembic.ini upgrade head`.
From any other directory, pass the absolute path to `backend/alembic.ini` with `-c`.
Script and import paths resolve relative to that file, including Windows paths
containing spaces; Alembic 1.16+ is required for `path_separator = os`.
`0001_baseline` is intentionally empty. `0002_core_domain` introduces organizations,
users, memberships, sources, hashed source credentials, ingestion batches, events
and outbox jobs. `0003_core_checks` adds scope-element and outbox lifecycle checks
without rewriting stored data; upgrading rejects existing rows that violate them.
`0004_incidents` adds tenant-scoped incidents, links, activity and optimistic versions.
No production Alert model is fabricated; its FK and adapter await Fuad.
`app/db/models.py` registers all 11 mappings for `migrations/env.py`.
Review autogenerated revisions before applying them.
Constraint and index names come from shared `Base.metadata`; check constraints
must have explicit names.

`get_session` is a FastAPI yield dependency that closes a session on success or
failure. Workers should use `with SessionLocal() as session:` for each unit of work.
The caller owns transaction boundaries: commit explicitly on success or use
`with session.begin():` to commit or roll back a transaction. Creating the engine
and session factory does not connect to PostgreSQL.

## Validation

With the Compose database running, execute from `backend`:

```powershell
ruff check app tests migrations
ruff format --check app tests migrations
pytest
```

The PostgreSQL test requires a local test server and a role with `CREATEDB` permission
(the Compose default role has it). It creates a uniquely named `sentinel_test_*`
database, removes conflicting database-selection query parameters, verifies the
effective database identity, then checks upgrade, schema drift, downgrade and upgrade
again. Cleanup drops only the database it successfully created. A separate unit test
checks revision generation in a temporary directory. It never migrates the database named in
`DATABASE_URL`. Use a local development/test server for this test, not production.
PostgreSQL availability is required for a full test run; connection failures fail
the test. To run only unit tests without PostgreSQL: `pytest -m "not postgres"`.
CI supplies PostgreSQL 17 for both Python 3.12 and 3.13.
A focused Windows CI job also runs configuration/path tests without PostgreSQL.
All test environments explicitly set `OUTBOX_MAX_ATTEMPTS=5`; this is a test policy,
not an application default. Set it before invoking pytest, including unit-only runs.

## Core persistence boundary

Tenant-owned references use composite foreign keys. Source creators reference a
same-organization membership; service code must additionally check active status.
Events reference both their tenant/source and tenant/batch, with a three-column
foreign key ensuring the batch belongs to that same source. Historical references
use PostgreSQL's default restrictive deletion behavior.

Event `raw_payload` stores the complete validated source envelope as JSONB, with a
separate binary canonical payload hash. Request hashes and idempotency keys belong
to batches; request IDs belong to individual HTTP attempts and are not event IDs.
The ingestion application service validates envelopes, canonicalizes content and
generates digests without rewriting existing raw events. Credentials store only a
digest and non-secret prefix; the credential service implements issuance,
verification and explicit revocation under the approved security policy.

Statuses use bounded strings with named checks. Events deliberately have no
authoritative severity: alert and incident severity checks will arrive with those
models. Module-local `values.py` files expose Literal types for the existing closed
value sets. They help static checking; future API/domain boundaries must also
validate values at runtime. Database columns remain VARCHAR with named checks.

Source credentials require at least one scope, no NULL or whitespace-only scope
elements, and expiry after creation. The scope check examines elements through
PostgreSQL JSONPath so it handles array elements without delimiter assumptions or
a new database function. Scope names are unrestricted here; the credential service
owns an explicit allowlist and must fail closed when authorizing credentials.

Outbox processing rows require a nonblank worker identity and lease expiry.
Completed rows require `completed_at`; pending attempts cannot exceed `max_attempts`
(equality is permitted). State transitions, retry scheduling, lease cleanup and
dead-letter/batch failure updates remain worker transaction responsibilities.
The existing `(organization_id, job_type, dedupe_key)` uniqueness tuple is unchanged.
The ingestion service derives the initial `event_batch.process` dedupe key from
the persisted batch UUID. Its PostgreSQL tests prove stable retry keys and distinct
keys for distinct accepted batches. The schema does
not enforce one job per batch independently of that key.

`updated_at` uses SQLAlchemy's existing `onupdate=func.now()` expression. Raw SQL
writers must explicitly maintain `updated_at`; no database trigger is installed.

The PostgreSQL tests cover identity uniqueness, cross-tenant rejection, same-source
batch references, row checks, JSONB retention, outbox states and transaction rollback.
Migration verification runs upgrade, downgrade through the empty baseline to base,
and upgrade again, checking schema drift at both upgrades. Databases are created
from `template0` and asserted empty before baseline/domain migrations. Downgrade
assertions include removal of domain constraints and indexes. PostgreSQL-normalized
reference DDL checks actual constraint/index definitions, including complete partial
predicates; mutation tests prove detection of meaningful drift. Fresh subprocesses
test Alembic model registration with and without its registry import.
All databases are uniquely named disposable databases; the configured development
schema is untouched.

## Ingestion application service

`app/modules/ingestion/validation.py` validates UTF-8 request bytes independently
of SQLAlchemy. It enforces strict batch/event envelopes, the v1 taxonomy, distinct
event IDs within each request, explicit-offset RFC3339 timestamps, finite JSON,
and the documented size limits. `IngestionLimits` provides configurable event count,
serialized event/payload bytes and total body bytes. Total size includes wire
whitespace; individual objects are measured as compact UTF-8 JSON.

Canonical event hashes use SHA-256 over sorted-key, compact UTF-8 JSON with occurrence
times normalized to UTC. Request hashes cover the ordered validated event envelopes,
excluding transport headers and the idempotency key. Fractional trailing zeroes are
normalized; digits beyond microsecond precision remain in raw envelopes and hashes,
while the TIMESTAMPTZ occurrence column uses PostgreSQL's microsecond precision.

Construct `IngestionService` with the shared session factory and a positive,
explicitly configured `max_attempts` policy. No retry default is invented here.
The factory must supply a fresh PostgreSQL session per call; the concurrency path
uses PostgreSQL's default READ COMMITTED isolation. `ingest(verified_context,
idempotency_key, body)` validates the whole body before opening that session, then
owns one top-level transaction and returns only after commit. It rechecks the scoped
source's active status under a shared row lock, without authenticating credentials.
Only the trusted authentication boundary may construct `VerifiedSourceContext`;
vendor payload fields do not determine ownership.

Batch and event inserts use PostgreSQL `ON CONFLICT DO NOTHING` against their named
unique constraints. A racing loser re-reads the committed row in a new statement.
Same-key/same-request retries return the immutable stored response with `replayed=True`,
even if the batch has since been processed. Different content under that key raises
`IDEMPOTENCY_KEY_REUSED`. Existing event identity with changed content raises
`EVENT_ID_CONFLICT` and rolls back the entire batch. Exact duplicate events retain
their original internal UUIDs; all-duplicate batches get no outbox job. A batch with
new events gets one job with its persisted UUID as dedupe key. Sorted event insertion
avoids deadlocks between reversed overlapping batches; response order stays unchanged.

`IngestionError` exposes documented codes and safe indexed validation issues. Storage
or commit failures return `INGESTION_UNAVAILABLE`; an uncertain commit is retried with
the same idempotency key. `IngestionResult.response` is the stored response body and
`replayed` supplies the HTTP adapter's replay flag. The HTTP adapter owns
status/header mapping, request IDs, authentication and streaming body limits before
buffering; the worker owns background processing.

## Source credential application service

`SourceCredentialService` uses the shared session factory to own a fresh transaction
for each `issue`, `verify` and `revoke` operation. The approved policy is recorded in
`docs/decisions/ADR-006-source-credential-security.md`. No migration is required.

`issue(principal, source_id, scopes=[EVENTS_INGEST], expires_at=...)` requires an
`AuthorizedSourceManagementPrincipal` already authorized by the upstream layer.
The service rechecks the active user and same-organization active membership; it
does not infer permission from membership role names. Never construct this principal
from request data or treat its constructor as an authorization operation.

Issuance requires active organization/source state and returns `IssuedSourceCredential`
only after commit. Its `secret` field contains `snt_v1_` plus 32 random bytes encoded
as unpadded Base64URL and is excluded from repr output. Only its 32-byte SHA-256
digest, public version prefix, scope and lifecycle metadata go to PostgreSQL.
Plaintext cannot be retrieved later. Callers must deliver it securely and never log
or persist it themselves. A failed/uncertain issuance cannot recover its secret from
the database; it must not expose an unconfirmed issuance result.

The only allowed scope is the typed `EVENTS_INGEST` constant (`events:ingest`). Both
issuance and verification reject empty, duplicate, blank, NULL or unknown scopes.
Expiry must be explicitly supplied: `None` means no expiry; aware datetimes normalize
to UTC, naive values and deadlines at/before issuance are rejected. Verification
rejects at the deadline, not just after it.

`verify(token)` accepts the canonical token only, queries by the unique digest index,
performs `hmac.compare_digest`, and rechecks current organization, source, revocation,
expiry and scopes under row locks. It returns a frozen `VerifiedSourceCredential`
with organization/source/credential UUIDs and immutable scopes, compatible with the
ingestion service's existing context. It contains no secret or digest. Reverify for
each request; optional `last_used_at` is not updated by this service.

Organization suspension and source disablement do not automatically revoke tokens;
reactivation restores only still-active, unexpired credentials. Rotation is another
issuance, followed by explicit `revoke(principal, source_id, credential_id)` after
replacement deployment. Revocation is tenant/source scoped and preserves its first
timestamp on repeated calls. It remains available during suspension/disablement
with an authorized principal and active membership. Error codes and SQL parameters
contain no plaintext token; HTTP mapping and upstream permission grants remain
outside this service.


## Incident workflow and authorization

See `docs/INCIDENT_API.md` and ADR-007. The service provides alert-backed creation,
assignment/reassignment, acknowledgement, resolution/closing/reopening, notes,
linking, cursor listing and versioned activity history. Mutations require the
latest `expected_version`; failures roll back state and activity together.

`VerifiedHumanIdentity` represents authentication only. A real
`IncidentAuthorizationProvider` must authorize it explicitly; no roles have
implicit grants. Both providers deny by default. An authorized principal's active
user, organization, membership and role binding are rechecked within each service
transaction. The source authentication path remains separate. OIDC verification
and role policy are not implemented. `AlertReader` must load and lock same-tenant
alerts in that transaction; its default denies creation/linking. Add Fuad's
composite alert FK before enabling the production adapter.

## Operator visibility

`GET /api/v1/health/live` checks the HTTP process; `/health/ready` checks database
connectivity and returns a redacted 503 on failure. Worker health separately
reports `alive`, `database`, `claim_ready`, and `handler_ready`; the latter remains
false until Fuad's processor is installed. `python -m app.workers.runner status`
prints aggregate pending/processing/completed/dead-letter counts and oldest pending
age, without exposing tenant or payload data. This CLI is operator-only, not a
public endpoint. API logs carry request IDs/status/duration without URLs, queries,
bodies or credentials. Worker logs carry worker/job IDs and fixed outcome codes.

[Operations](../docs/OPERATIONS.md) covers clean deployment, secret configuration,
backup/restore, failure diagnosis and rollback. [Handover](../docs/BACKEND_HANDOVER.md)
records exact test counts and integration limitations. A locally passing suite
alone does not demonstrate Docker/CI or teammate acceptance.
