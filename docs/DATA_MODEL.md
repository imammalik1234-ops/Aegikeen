# Sentinel Data Model v1

**Status:** MVP implementation baseline  
**Applies to:** PostgreSQL 17, SQLAlchemy 2, Alembic  
**Related work:** SNT-01, SNT-04, SNT-05  
**Scope:** Initial tenant, ingestion, detection, alert, incident, audit and AI-investigation persistence

This document turns the logical ERD into an implementable relational design. It is the source of truth for the initial schema decisions. The first eight core tables are implemented by revisions 0002/0003; revision 0004 adds incidents, incident_alerts and incident_activities. Detection/rules/alerts, generic audit and AI tables below remain design contracts. The original 0001 baseline remains intentionally empty.

## 1. Design principles

1. **Tenant ownership is explicit.** Every tenant-owned row has a non-null `organization_id`.
2. **Tenant boundaries are relational as well as procedural.** Composite foreign keys prevent a row in one organization from referencing a parent row in another organization.
3. **Events are immutable observations.** Corrections or enrichment create additional processing state; they do not silently rewrite the submitted raw event.
4. **Alerts are detection outputs.** They retain the exact immutable rule version and evidence that produced them.
5. **Incidents are analyst-managed cases.** They group alerts and record lifecycle activity separately from events and alerts.
6. **The outbox is durable work.** Accepted event data and its processing job commit in one PostgreSQL transaction.
7. **AI output is advisory history.** Investigation runs and their evidence references never overwrite canonical alert or incident fields.
8. **Migrations own schema evolution.** Do not use `Base.metadata.create_all()` for application schema creation.

## 2. Logical entity relationship diagram

The diagram is logical. Exact SQLAlchemy column definitions and migration details are introduced in the relevant implementation tickets.

```mermaid
erDiagram
    ORGANIZATIONS ||--o{ MEMBERSHIPS : has
    USERS ||--o{ MEMBERSHIPS : joins
    ORGANIZATIONS ||--o{ SECURITY_SOURCES : owns
    SECURITY_SOURCES ||--o{ SOURCE_CREDENTIALS : authenticates
    ORGANIZATIONS ||--o{ INGESTION_BATCHES : receives
    SECURITY_SOURCES ||--o{ INGESTION_BATCHES : submits
    INGESTION_BATCHES ||--o{ SECURITY_EVENTS : contains
    SECURITY_SOURCES ||--o{ SECURITY_EVENTS : emits
    ORGANIZATIONS ||--o{ SECURITY_EVENTS : owns
    INGESTION_BATCHES ||--o{ OUTBOX_JOBS : schedules
    ORGANIZATIONS ||--o{ DETECTION_RULES : configures
    DETECTION_RULES ||--o{ DETECTION_RULE_VERSIONS : versions
    DETECTION_RULE_VERSIONS ||--o{ ALERTS : triggers
    ORGANIZATIONS ||--o{ ALERTS : owns
    ALERTS ||--o{ ALERT_EVIDENCE : supported_by
    SECURITY_EVENTS ||--o{ ALERT_EVIDENCE : supports
    ORGANIZATIONS ||--o{ INCIDENTS : owns
    INCIDENTS ||--o{ INCIDENT_ALERTS : contains
    ALERTS ||--o{ INCIDENT_ALERTS : grouped_into
    INCIDENTS ||--o{ INCIDENT_ACTIVITIES : records
    USERS o|--o{ INCIDENT_ACTIVITIES : performs
    ORGANIZATIONS ||--o{ AUDIT_RECORDS : owns
    USERS o|--o{ AUDIT_RECORDS : performs
    ORGANIZATIONS ||--o{ AI_INVESTIGATION_RUNS : owns
    INCIDENTS ||--o{ AI_INVESTIGATION_RUNS : investigated_by
    USERS ||--o{ AI_INVESTIGATION_RUNS : requests
    AI_INVESTIGATION_RUNS ||--o{ AI_RUN_EVIDENCE : references
    SECURITY_EVENTS ||--o{ AI_RUN_EVIDENCE : cited_by

    ORGANIZATIONS {
        uuid id PK
        string name
        string slug UK
        string status
        timestamptz created_at
    }
    USERS {
        uuid id PK
        string oidc_issuer
        string oidc_subject
        string email
        string display_name
        timestamptz created_at
    }
    MEMBERSHIPS {
        uuid organization_id PK,FK
        uuid user_id PK,FK
        string role
        string status
        timestamptz created_at
    }
    SECURITY_SOURCES {
        uuid id PK
        uuid organization_id FK
        string name
        string source_type
        string status
        timestamptz created_at
    }
    SOURCE_CREDENTIALS {
        uuid id PK
        uuid organization_id FK
        uuid source_id FK
        string credential_prefix
        string credential_hash UK
        timestamptz expires_at
        timestamptz revoked_at
    }
    INGESTION_BATCHES {
        uuid id PK
        uuid organization_id FK
        uuid source_id FK
        string idempotency_key
        string request_hash
        string status
        int accepted_count
        int duplicate_count
        jsonb response_snapshot
        timestamptz received_at
    }
    SECURITY_EVENTS {
        uuid id PK
        uuid organization_id FK
        uuid source_id FK
        uuid ingestion_batch_id FK
        string external_event_id
        string event_class
        string event_type
        string schema_version
        timestamptz occurred_at
        timestamptz received_at
        jsonb raw_payload
        jsonb normalized_payload
        string payload_hash
    }
    OUTBOX_JOBS {
        uuid id PK
        uuid organization_id FK
        uuid ingestion_batch_id FK
        string job_type
        string dedupe_key
        string status
        int attempts
        timestamptz available_at
        timestamptz lease_expires_at
    }
    DETECTION_RULES {
        uuid id PK
        uuid organization_id FK
        string rule_key
        string name
        string status
    }
    DETECTION_RULE_VERSIONS {
        uuid id PK
        uuid organization_id FK
        uuid rule_id FK
        int version_number
        jsonb definition
        string checksum
        timestamptz published_at
    }
    ALERTS {
        uuid id PK
        uuid organization_id FK
        uuid rule_version_id FK
        string fingerprint
        timestamptz window_start
        string severity
        string status
        timestamptz first_seen_at
        timestamptz last_seen_at
    }
    ALERT_EVIDENCE {
        uuid organization_id PK,FK
        uuid alert_id PK,FK
        uuid event_id PK,FK
        string evidence_role
    }
    INCIDENTS {
        uuid id PK
        uuid organization_id FK
        uuid assigned_to_user_id FK
        string title
        string severity
        string status
        timestamptz created_at
        timestamptz updated_at
    }
    INCIDENT_ALERTS {
        uuid organization_id PK,FK
        uuid incident_id PK,FK
        uuid alert_id PK,FK
        timestamptz linked_at
    }
    INCIDENT_ACTIVITIES {
        uuid id PK
        uuid organization_id FK
        uuid incident_id FK
        uuid actor_user_id FK
        string action
        jsonb details
        timestamptz created_at
    }
    AUDIT_RECORDS {
        uuid id PK
        uuid organization_id FK
        uuid actor_user_id FK
        string actor_type
        string action
        string resource_type
        uuid resource_id
        jsonb metadata
        timestamptz created_at
    }
    AI_INVESTIGATION_RUNS {
        uuid id PK
        uuid organization_id FK
        uuid incident_id FK
        uuid requested_by_user_id FK
        string provider
        string model_id
        string prompt_version
        string schema_version
        string evidence_pack_hash
        string status
        jsonb result
        int input_tokens
        int output_tokens
        int latency_ms
        timestamptz created_at
    }
    AI_RUN_EVIDENCE {
        uuid organization_id PK,FK
        uuid ai_run_id PK,FK
        uuid event_id PK,FK
        string evidence_id
    }
```

## 3. Conventions

### 3.1 Identifiers

- Internal primary keys are PostgreSQL `UUID` values generated by the database with `gen_random_uuid()` or by the application before insert.
- Public API paths use opaque internal UUIDs only after authorization. They are identifiers, not authorization tokens.
- `external_event_id` is a source-owned string. It is not a Sentinel primary key and is unique only within one organization/source pair.
- OIDC identity is the pair `(oidc_issuer, oidc_subject)`; email is mutable profile data and is not a login primary key.
- AI evidence IDs are stable identifiers inside an investigation run and must resolve to the exact event references persisted for that run.

### 3.2 Time

- Persist instants as PostgreSQL `TIMESTAMPTZ`.
- Accept RFC 3339 timestamps with an explicit UTC offset. Reject naive timestamps.
- Normalize API timestamps to UTC before hashing or persistence.
- `occurred_at` is provided by the source and describes when the event happened.
- `received_at` is assigned by Sentinel at ingestion. Never trust a client-supplied receipt time.
- `created_at` and `updated_at` are server/database-managed record timestamps.

### 3.3 Status and enum storage

Use bounded `VARCHAR` columns with named `CHECK` constraints for MVP statuses and severities rather than PostgreSQL native enum types. This keeps additions and renames manageable through ordinary Alembic migrations. Every check constraint must have an explicit stable name because the shared SQLAlchemy naming convention includes `%(constraint_name)s`.

Canonical values:

| Domain | Values |
|---|---|
| Organization | `active`, `suspended` |
| Membership role | `owner`, `admin`, `analyst`, `viewer` |
| Membership status | `invited`, `active`, `suspended` |
| Security source | `active`, `disabled` |
| Source credential | active when `revoked_at IS NULL` and not expired; otherwise unusable |
| Ingestion batch | `accepted`, `duplicate`, `processing`, `processed`, `failed` |
| Outbox job | `pending`, `processing`, `completed`, `dead_letter` |
| Detection rule | `draft`, `published`, `disabled`, `archived` |
| Alert severity | `info`, `low`, `medium`, `high`, `critical` |
| Alert status | `open`, `acknowledged`, `resolved`, `suppressed` |
| Incident status | `open`, `investigating`, `resolved`, `closed` |
| AI investigation run | `pending`, `completed`, `failed`, `refused` |
| Audit actor type | `user`, `source`, `system` |

Event severity is deliberately not part of the source event envelope. A source may include vendor-specific severity in its payload, but Sentinel's alert severity is assigned by the deterministic detection rule. The LLM cannot assign or change alert severity.

## 4. Table responsibilities and required fields

The lists below define the initial schema boundary. Optional operational columns may be added through reviewed migrations, but must not weaken the constraints.

### 4.1 Organizations and users

**organizations**

- `id UUID PRIMARY KEY`
- `name VARCHAR(160) NOT NULL`
- `slug VARCHAR(80) NOT NULL UNIQUE` — lower-case, URL-safe identifier.
- `status VARCHAR(20) NOT NULL` — `active` or `suspended`.
- `created_at TIMESTAMPTZ NOT NULL`
- `updated_at TIMESTAMPTZ NOT NULL`

**users**

- `id UUID PRIMARY KEY`
- `oidc_issuer TEXT NOT NULL`
- `oidc_subject TEXT NOT NULL`
- `email TEXT NULL`
- `display_name TEXT NULL`
- `status VARCHAR(20) NOT NULL`
- `created_at TIMESTAMPTZ NOT NULL`
- Unique constraint on `(oidc_issuer, oidc_subject)`.

Email is not globally unique: the same user may change email, and email addresses are not stable identity keys.

**memberships**

- `organization_id UUID NOT NULL`
- `user_id UUID NOT NULL`
- `role VARCHAR(20) NOT NULL`
- `status VARCHAR(20) NOT NULL`
- `created_at TIMESTAMPTZ NOT NULL`
- `updated_at TIMESTAMPTZ NOT NULL`
- Composite primary key `(organization_id, user_id)`.
- Foreign keys to `organizations.id` and `users.id`.

The membership row is the authorization relationship. Organization context is derived from the verified user and an active membership, not from a request-body field.

### 4.2 Sources and credentials

**security_sources**

- `id UUID PRIMARY KEY`
- `organization_id UUID NOT NULL`
- `name VARCHAR(160) NOT NULL`
- `source_type VARCHAR(40) NOT NULL`
- `status VARCHAR(20) NOT NULL`
- `created_by_user_id UUID NULL`
- `created_at TIMESTAMPTZ NOT NULL`
- `updated_at TIMESTAMPTZ NOT NULL`
- `last_seen_at TIMESTAMPTZ NULL`
- Unique constraint `(organization_id, id)` to support tenant-scoped foreign keys.
- Unique constraint `(organization_id, name)` for source naming within an organization.

**source_credentials**

- `id UUID PRIMARY KEY`
- `organization_id UUID NOT NULL`
- `source_id UUID NOT NULL`
- `credential_prefix VARCHAR(24) NOT NULL` — non-secret lookup hint.
- `credential_hash BYTEA NOT NULL UNIQUE` — one-way digest of a high-entropy token; plaintext is never stored.
- `scopes TEXT[] NOT NULL` — MVP source credential scope includes event ingestion only.
- `created_at TIMESTAMPTZ NOT NULL`
- `expires_at TIMESTAMPTZ NULL`
- `revoked_at TIMESTAMPTZ NULL`
- `last_used_at TIMESTAMPTZ NULL`
- Composite foreign key `(organization_id, source_id)` to `security_sources(organization_id, id)`.

Show a newly generated source secret once. Rotation creates a new credential; revocation timestamps the old credential. Do not log secret material or place it in event payloads.

[ADR-006](decisions/ADR-006-source-credential-security.md) defines the approved v1
token format, 32-byte SHA-256 digest, `events:ingest` allowlist and trusted management
principal boundary. Expiry is an explicit issuance argument (`None` means no expiry).
Rotation does not revoke automatically; revocation follows deployment/verification
of the replacement. Organization suspension and source disablement block issuance
and verification without changing credential lifecycle fields.

### 4.3 Ingestion batches, events and outbox

**ingestion_batches**

- `id UUID PRIMARY KEY`
- `organization_id UUID NOT NULL`
- `source_id UUID NOT NULL`
- `idempotency_key VARCHAR(128) NOT NULL`
- `request_hash BYTEA NOT NULL` — hash of canonicalized validated request content.
- `status VARCHAR(20) NOT NULL`
- `received_count INTEGER NOT NULL`
- `accepted_count INTEGER NOT NULL`
- `duplicate_count INTEGER NOT NULL`
- `response_snapshot JSONB NOT NULL` — exact application response body for replay.
- `received_at TIMESTAMPTZ NOT NULL`
- `processed_at TIMESTAMPTZ NULL`
- Unique constraint `(organization_id, id)`.
- Unique constraint `(organization_id, source_id, idempotency_key)`.
- Composite foreign key `(organization_id, source_id)` to the owning source.

**security_events**

- `id UUID PRIMARY KEY`
- `organization_id UUID NOT NULL`
- `source_id UUID NOT NULL`
- `ingestion_batch_id UUID NOT NULL`
- `external_event_id VARCHAR(255) NOT NULL`
- `event_class VARCHAR(32) NOT NULL`
- `event_type VARCHAR(100) NOT NULL`
- `schema_version VARCHAR(16) NOT NULL`
- `occurred_at TIMESTAMPTZ NOT NULL`
- `received_at TIMESTAMPTZ NOT NULL`
- `raw_payload JSONB NOT NULL` — validated submitted event envelope, preserved semantically.
- `normalized_payload JSONB NULL` — canonical fields produced by the normalizer.
- `payload_hash BYTEA NOT NULL` — hash used to detect conflicting reuse of an external event ID.
- `normalized_at TIMESTAMPTZ NULL`
- Unique constraint `(organization_id, id)`.
- Unique constraint `(organization_id, source_id, external_event_id)`.
- Composite foreign keys to the matching source and ingestion batch.
- Check constraint requiring `raw_payload` to be a JSON object.

The database stores JSONB semantics, not the original HTTP byte stream. If byte-for-byte wire retention ever becomes a requirement, that is a separate storage decision.

**outbox_jobs**

- `id UUID PRIMARY KEY`
- `organization_id UUID NOT NULL`
- `ingestion_batch_id UUID NOT NULL`
- `job_type VARCHAR(64) NOT NULL` — initial value `event_batch.process`.
- `dedupe_key VARCHAR(160) NOT NULL` — deterministic key, initially the batch UUID.
- `status VARCHAR(20) NOT NULL`
- `attempts INTEGER NOT NULL DEFAULT 0`
- `max_attempts INTEGER NOT NULL`
- `available_at TIMESTAMPTZ NOT NULL`
- `locked_by VARCHAR(100) NULL`
- `lease_expires_at TIMESTAMPTZ NULL`
- `last_error_code VARCHAR(100) NULL`
- `last_error_at TIMESTAMPTZ NULL`
- `created_at TIMESTAMPTZ NOT NULL`
- `completed_at TIMESTAMPTZ NULL`
- Unique constraint `(organization_id, id)`.
- Unique constraint `(organization_id, job_type, dedupe_key)`.
- Composite foreign key to `ingestion_batches(organization_id, id)`.

The initial ingestion service creates one processing job per accepted batch. It must derive the initial `event_batch.process` dedupe key from the persisted batch UUID and test that invariant when ingestion is implemented. The schema retains `(organization_id, job_type, dedupe_key)` uniqueness; it does not independently bind the dedupe key to the batch. Jobs contain references, not duplicated event payloads.

### 4.4 Detection and alerts

**detection_rules**

- `id UUID PRIMARY KEY`
- `organization_id UUID NOT NULL`
- `rule_key VARCHAR(100) NOT NULL`
- `name VARCHAR(160) NOT NULL`
- `description TEXT NULL`
- `status VARCHAR(20) NOT NULL`
- `created_at TIMESTAMPTZ NOT NULL`
- `updated_at TIMESTAMPTZ NOT NULL`
- Unique constraint `(organization_id, id)`.
- Unique constraint `(organization_id, rule_key)`.

**detection_rule_versions**

- `id UUID PRIMARY KEY`
- `organization_id UUID NOT NULL`
- `rule_id UUID NOT NULL`
- `version_number INTEGER NOT NULL`
- `definition JSONB NOT NULL`
- `checksum BYTEA NOT NULL`
- `created_by_user_id UUID NULL`
- `created_at TIMESTAMPTZ NOT NULL`
- `published_at TIMESTAMPTZ NULL`
- Unique constraint `(organization_id, id)`.
- Unique constraint `(organization_id, rule_id, version_number)`.
- Composite foreign key `(organization_id, rule_id)` to `detection_rules`.

Published versions are immutable. A rule change creates a new version; an alert always references the exact version used.

**alerts**

- `id UUID PRIMARY KEY`
- `organization_id UUID NOT NULL`
- `rule_version_id UUID NOT NULL`
- `fingerprint VARCHAR(160) NOT NULL`
- `window_start TIMESTAMPTZ NOT NULL` — deterministic UTC time bucket used with the fingerprint.
- `title VARCHAR(200) NOT NULL`
- `description TEXT NULL`
- `severity VARCHAR(20) NOT NULL`
- `status VARCHAR(20) NOT NULL`
- `first_seen_at TIMESTAMPTZ NOT NULL`
- `last_seen_at TIMESTAMPTZ NOT NULL`
- `event_count INTEGER NOT NULL DEFAULT 1`
- `created_at TIMESTAMPTZ NOT NULL`
- `updated_at TIMESTAMPTZ NOT NULL`
- Unique constraint `(organization_id, id)`.
- Composite foreign key to the matching rule version.

The initial alert deduplication rule uses a stable rule fingerprint plus a fixed UTC window (initially 15 minutes). This makes concurrent creation enforceable with a unique constraint. It is intentionally simpler than a sliding-window query. New alerts in later windows can still be grouped into the same incident.

**alert_evidence**

- `organization_id UUID NOT NULL`
- `alert_id UUID NOT NULL`
- `event_id UUID NOT NULL`
- `evidence_role VARCHAR(40) NOT NULL`
- `created_at TIMESTAMPTZ NOT NULL`
- Composite primary key `(organization_id, alert_id, event_id)`.
- Composite foreign keys to both `alerts(organization_id, id)` and `security_events(organization_id, id)`.

These constraints prevent an alert in one organization from citing an event in another.

### 4.5 Incidents, activity and audit

**incidents**

- `id UUID PRIMARY KEY`
- `organization_id UUID NOT NULL`
- `title VARCHAR(200) NOT NULL`
- `description TEXT NULL`
- `severity VARCHAR(20) NOT NULL`
- `status VARCHAR(20) NOT NULL`
- `assigned_to_user_id UUID NULL`
- `created_at TIMESTAMPTZ NOT NULL`
- `updated_at TIMESTAMPTZ NOT NULL`
- `resolved_at TIMESTAMPTZ NULL`
- `version INTEGER NOT NULL DEFAULT 1`, positive; required optimistic-concurrency token.
- Unique constraint `(organization_id, id)`.
- Composite foreign key `(organization_id, assigned_to_user_id)` to `memberships(organization_id, user_id)`. A null assignee is allowed.

Assignment requires an active membership in service logic. The foreign key prevents cross-organization assignment.

**incident_alerts**

- `organization_id UUID NOT NULL`
- `incident_id UUID NOT NULL`
- `alert_id UUID NOT NULL`
- `linked_at TIMESTAMPTZ NOT NULL`
- `linked_by_user_id UUID NULL`
- Composite primary key `(organization_id, incident_id, alert_id)`.
- Implemented composite foreign keys to incident and optional membership. The alert foreign key awaits Fuad's production alert table and a coordinated migration; the default AlertReader denies creation/linking until integration. See ADR-007.

The association supports explicit analyst grouping and later regrouping. The correlation service must not create duplicate links.

**incident_activities**

- `id UUID PRIMARY KEY`
- `organization_id UUID NOT NULL`
- `incident_id UUID NOT NULL`
- `actor_user_id UUID NULL` — null for system-generated activity.
- `action VARCHAR(64) NOT NULL`
- `version INTEGER NOT NULL`, positive; unique `(organization_id, incident_id, version)`.
- `details JSONB NOT NULL DEFAULT '{}'`
- `created_at TIMESTAMPTZ NOT NULL`
- Composite foreign key to the incident.
- Composite foreign key to membership when `actor_user_id` is non-null.

This is the case timeline: assigned, acknowledged, status changed, alert linked/unlinked, analyst note added, and similar domain activity. It is append-only through normal application paths.

**audit_records**

- `id UUID PRIMARY KEY`
- `organization_id UUID NOT NULL`
- `actor_type VARCHAR(20) NOT NULL`
- `actor_user_id UUID NULL`
- `actor_source_id UUID NULL`
- `action VARCHAR(100) NOT NULL`
- `resource_type VARCHAR(80) NOT NULL`
- `resource_id UUID NULL`
- `request_id UUID NULL`
- `metadata JSONB NOT NULL DEFAULT '{}'`
- `created_at TIMESTAMPTZ NOT NULL`

Use separate tenant-scoped foreign keys for user and source actors, plus a check constraint that matches the actor type to the appropriate actor column. Generic resource references are not foreign keys; service-level authorization checks them. Normal application roles receive insert/select but not update/delete permissions in the hardened deployment.

### 4.6 AI investigation records

**ai_investigation_runs**

- `id UUID PRIMARY KEY`
- `organization_id UUID NOT NULL`
- `incident_id UUID NOT NULL`
- `requested_by_user_id UUID NOT NULL`
- `provider VARCHAR(40) NOT NULL`
- `model_id VARCHAR(120) NOT NULL`
- `prompt_version VARCHAR(40) NOT NULL`
- `schema_version VARCHAR(40) NOT NULL`
- `evidence_pack_hash BYTEA NOT NULL`
- `status VARCHAR(20) NOT NULL`
- `result JSONB NULL`
- `input_tokens INTEGER NULL`
- `output_tokens INTEGER NULL`
- `latency_ms INTEGER NULL`
- `created_at TIMESTAMPTZ NOT NULL`
- `completed_at TIMESTAMPTZ NULL`
- Composite foreign key to the incident and requesting membership.

**ai_run_evidence**

- `organization_id UUID NOT NULL`
- `ai_run_id UUID NOT NULL`
- `event_id UUID NOT NULL`
- `evidence_id VARCHAR(100) NOT NULL`
- Composite primary key `(organization_id, ai_run_id, event_id)`.
- Unique constraint `(organization_id, ai_run_id, evidence_id)`.
- Composite foreign keys to the AI run and event.

The server builds the bounded evidence pack before calling a model. Only references in that exact pack may be cited in the result. No model-provided SQL or external event IDs are accepted as proof of citation validity.

## 5. Tenant-scope constraints

Every tenant-owned table listed above stores `organization_id`, including association and child tables. Add a unique candidate key `(organization_id, id)` to tenant-owned parents that need composite references.

Required composite references include:

| Child | Parent | Required relationship |
|---|---|---|
| source_credentials | security_sources | same organization and source |
| ingestion_batches | security_sources | same organization and source |
| security_events | security_sources | same organization and source |
| security_events | ingestion_batches | same organization and batch |
| outbox_jobs | ingestion_batches | same organization and batch |
| detection_rule_versions | detection_rules | same organization and rule |
| alerts | detection_rule_versions | same organization and rule version |
| alert_evidence | alerts + security_events | same organization for both |
| incidents | memberships | assignee belongs to same organization |
| incident_alerts | incidents + alerts | same organization for both |
| incident_activities | incidents + memberships | same organization |
| audit_records | memberships / sources | actor belongs to same organization |
| ai_investigation_runs | incidents + memberships | same organization |
| ai_run_evidence | AI runs + security_events | same organization |

Application queries must still apply tenant scope on every read/write. Composite foreign keys are a persistence safety net, not a replacement for authorization.

PostgreSQL Row-Level Security (RLS) is a planned defence-in-depth layer for SNT-10/security hardening, not a prerequisite for the first model migration. Before enabling it, define and test transaction-local tenant context, pool cleanup, role privileges and fail-closed behavior. The runtime role must not own protected tables or have `BYPASSRLS`.

## 6. Index plan

Create indexes for real access paths, not every column.

| Table | Index | Query served |
|---|---|---|
| memberships | `(user_id, status)` | Resolve active organizations for a principal |
| security_sources | `(organization_id, status)` | List active/disabled sources by tenant |
| source_credentials | unique `credential_hash`; index `credential_prefix` | Authenticate a source credential |
| ingestion_batches | unique `(organization_id, source_id, idempotency_key)` | Replay detection |
| ingestion_batches | `(organization_id, received_at DESC)` | Batch history |
| security_events | unique `(organization_id, source_id, external_event_id)` | Event deduplication |
| security_events | `(organization_id, occurred_at DESC, id)` | Tenant event timeline |
| security_events | `(organization_id, source_id, occurred_at DESC)` | Source event investigation |
| security_events | `(organization_id, ingestion_batch_id)` | Load one batch for processing |
| outbox_jobs | partial `(available_at, created_at)` where status is pending | Worker claim queue |
| outbox_jobs | `(status, lease_expires_at)` for processing leases | Find expired leases |
| detection_rule_versions | unique `(organization_id, rule_id, version_number)` | Resolve a rule version |
| alerts | `(organization_id, status, severity, last_seen_at DESC)` | Alert queue filters |
| alerts | unique `(organization_id, fingerprint, window_start)` | Concurrency-safe alert dedupe |
| alert_evidence | `(organization_id, event_id)` | Reverse lookup from event to alerts |
| incidents | `(organization_id, status, updated_at DESC)` | Incident list |
| incidents | `(organization_id, assigned_to_user_id, status)` | Analyst work queue |
| incident_alerts | `(organization_id, alert_id)` | Find incidents for an alert |
| incident_activities | `(organization_id, incident_id, created_at, id)` | Incident timeline |
| audit_records | `(organization_id, created_at DESC)` | Tenant audit history |
| ai_investigation_runs | `(organization_id, incident_id, created_at DESC)` | Investigation history |
| ai_run_evidence | `(organization_id, ai_run_id, evidence_id)` | Validate/display AI citations |

Do not add a GIN index to every JSONB field. Index normalized fields used in actual filters. Consider event partitioning, BRIN or specialized search only after measured volume justifies the operational complexity.

## 7. Delete and retention policy

- Disable organizations, users, sources and rules through status fields; do not hard-delete operational history as a normal workflow.
- Revoke credentials by setting `revoked_at`; do not delete credential history immediately.
- Events, alert evidence, incident history and audit records are retained according to an explicit product retention policy. The MVP must not invent automatic purging.
- Foreign keys default to restrictive behavior for historical records. Use cascading deletion only for disposable test data or deliberately approved child records.
- Any retention purge must be tenant-scoped, audited, tested and coordinated with legal/customer requirements.
- Raw telemetry may contain secrets or personal data. Apply payload size limits, field minimization, access controls and a future redaction/retention policy. Never include credential material in normalized evidence.

## 8. Migration sequence

Implement the schema in dependency order, each step with an Alembic migration and tests:

1. organizations, users, memberships
2. security_sources, source_credentials
3. ingestion_batches, security_events, outbox_jobs
4. detection_rules, detection_rule_versions
5. alerts, alert_evidence
6. incidents, incident_alerts, incident_activities
7. audit_records
8. ai_investigation_runs, ai_run_evidence

Use named constraints consistent with `Base.metadata`. Include both upgrade and downgrade operations. Test against PostgreSQL 17, not SQLite alone, because composite constraints, JSONB, partial indexes, locking and RLS behavior are PostgreSQL-specific.

## 9. Decisions recorded

- [ADR-001: Tenant boundaries and composite keys](decisions/ADR-001-tenant-boundaries.md)
- [ADR-002: Atomic batch validation and idempotency](decisions/ADR-002-atomic-batch-ingestion.md)
- [ADR-003: PostgreSQL transactional outbox](decisions/ADR-003-transactional-outbox.md)
- [ADR-004: Separate events, alerts and incidents](decisions/ADR-004-event-alert-incident-separation.md)
- [ADR-005: Check constraints instead of PostgreSQL enums](decisions/ADR-005-status-storage.md)

## 10. Implementation boundary

This design does not add domain SQLAlchemy models or migrations by itself. The next implementation slice is organization/source/ingestion persistence, after the event contract in `API_CONTRACTS.md` is treated as the shared v1 interface. The current `0001_baseline` remains empty until the first real domain schema migration is ready.


## 11. Database-enforced checks

In addition to foreign keys and uniqueness, use explicit named constraints for values and row invariants. The exact constraint names are migration-owned, but the following invariants are required:

| Table | Database invariant |
|---|---|
| organizations | status is `active` or `suspended`; name and slug are non-empty |
| users | status is `active` or `disabled`; OIDC issuer and subject are non-empty |
| memberships | role is `owner`, `admin`, `analyst` or `viewer`; status is `invited`, `active` or `suspended` |
| security_sources | status is `active` or `disabled`; name and source type are non-empty |
| source_credentials | scopes are non-empty with no NULL or blank elements; scope-name allowlisting belongs to the credential service; expiry, when present, is later than creation |
| ingestion_batches | status is a defined batch state; counts are non-negative; received count equals accepted plus duplicate counts |
| security_events | event class belongs to the v1 taxonomy; raw payload is a JSON object |
| outbox_jobs | attempts are non-negative; max attempts is positive; status is a defined outbox state; processing rows have a nonblank worker identity and lease expiry; completed rows have a completion timestamp; pending attempts do not exceed max attempts |
| detection_rules | status is `draft`, `published`, `disabled` or `archived` |
| detection_rule_versions | version number is positive; checksum is non-empty; published versions have a publication timestamp |
| alerts | severity and status belong to defined values; first seen is not later than last seen; event count is positive |
| alert_evidence | evidence role is non-empty |
| incidents | severity and status belong to defined values; assignment references a same-organization membership |
| incident_alerts | linked timestamp is non-null |
| incident_activities | action is non-empty; details is a JSON object |
| audit_records | actor type matches exactly one actor column; metadata is a JSON object |
| ai_investigation_runs | status is a defined AI state; token and latency values are non-negative when present |
| ai_run_evidence | evidence ID is non-empty |

For audit actors, use a named check equivalent to:

```sql
(actor_type = 'user' AND actor_user_id IS NOT NULL AND actor_source_id IS NULL)
OR (actor_type = 'source' AND actor_user_id IS NULL AND actor_source_id IS NOT NULL)
OR (actor_type = 'system' AND actor_user_id IS NULL AND actor_source_id IS NULL)
```

Add composite tenant-scoped foreign keys from `security_sources.created_by_user_id`, `detection_rule_versions.created_by_user_id`, and `incident_alerts.linked_by_user_id` to `memberships(organization_id, user_id)`. Audit user and source actor references use separate composite foreign keys.

Some business invariants cannot be expressed safely as ordinary row checks (for example, membership must be active at assignment time, or a rule version must remain immutable after publication). Enforce those in domain services and transaction boundaries, and cover them with PostgreSQL integration tests.

## Incident implementation boundary

See [ADR-007](decisions/ADR-007-incident-integration-boundaries.md) and [Incident API](INCIDENT_API.md). Incident severity is derived from verified alerts; lifecycle and resolution timestamps are checked. Each mutation locks the case and commits its next version with one actor-scoped activity. Generic audit_records remain planned; incident_activities supply the implemented case audit trail. No role-to-permission mapping is inferred.
