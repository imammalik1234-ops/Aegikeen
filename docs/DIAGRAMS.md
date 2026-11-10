# Sentinel — System Diagrams

These diagrams describe the proposed MVP architecture as of 11 November 2026. They are design artefacts, not claims that every component has already been implemented. Keep them synchronized with the ERD, API contracts and architecture decision records.

## 1. System context

Shows Sentinel's external actors and the boundary of the platform.

```mermaid
flowchart LR
    subgraph Customer["Customer environment"]
        AG["Security agents"]
        CL["Cloud services"]
        SV["Servers and applications"]
        NW["Network / security tools"]
        AN["Security analyst"]
    end

    subgraph Sentinel["Sentinel platform"]
        ING["Authenticated event ingestion"]
        DET["Normalization and detection"]
        CASE["Alert and incident management"]
        AI["AI investigation assistant"]
        UI["Analyst web application"]
    end

    LLM["External model provider"]

    AG --> ING
    CL --> ING
    SV --> ING
    NW --> ING
    ING --> DET --> CASE
    AN --> UI
    UI <--> CASE
    UI --> AI
    AI --> LLM
    LLM --> AI
    AI --> UI
```

**Boundary:** customer telemetry enters through authenticated source endpoints. The model provider is an external data processor and receives only a bounded, minimized evidence pack after authorization and redaction.

## 2. High-level application architecture

```mermaid
flowchart TB
    subgraph Edge["Edge and clients"]
        AG["Agents / integrations"]
        BROWSER["Analyst browser"]
        HTTPS["HTTPS ingress / reverse proxy"]
    end

    subgraph App["Sentinel modular monolith — one codebase"]
        API["FastAPI API process"]
        AUTH["Identity, RBAC and tenant context"]
        ORG["Organizations and sources"]
        ING["Batch ingestion"]
        EVENT["Event and normalization domain"]
        DET["Detection and correlation domain"]
        ALERT["Alerts and incidents domain"]
        AUDIT["Audit service"]
        AISVC["AI investigation service"]
        EVID["Evidence pack builder"]
        VALID["Response and citation validator"]
        PROVIDER["Model provider adapter"]
        WORKER["Independent Python worker process"]
    end

    subgraph DB["PostgreSQL"]
        CORE[("Organizations / users / sources")]
        EVENTS[("Events / ingestion batches")]
        OUTBOX[("Outbox jobs")]
        DETDATA[("Rules / alerts / incidents")]
        AIDATA[("AI runs / evidence references")]
        AUDITDATA[("Audit records")]
    end

    MODEL["External LLM API"]
    OBS["Logs / metrics / traces"]
    SECRETS["Secret manager / environment"]

    AG --> HTTPS --> API
    BROWSER <--> HTTPS
    API --> AUTH
    AUTH --> ORG
    AUTH --> ING
    AUTH --> ALERT
    ORG --> CORE
    ING --> EVENT --> EVENTS
    ING --> OUTBOX
    OUTBOX --> WORKER
    WORKER --> EVENT
    WORKER --> DET --> DETDATA
    DET --> ALERT
    ALERT --> DETDATA
    API --> AUDIT --> AUDITDATA
    API --> AISVC
    AISVC --> EVID
    EVID --> EVENTS
    EVID --> DETDATA
    EVID --> PROVIDER
    PROVIDER <--> MODEL
    PROVIDER --> VALID
    VALID --> AIDATA
    AISVC --> AUDIT
    API --> OBS
    WORKER --> OBS
    AISVC --> OBS
    SECRETS --> API
    SECRETS --> WORKER
```

**Architecture rule:** routers coordinate HTTP concerns; domain services own business logic; SQLAlchemy handles persistence; the worker runs independently of an HTTP request. The LLM never connects directly to PostgreSQL.

## 3. Event ingestion and outbox sequence

The API confirms acceptance only after the event and durable work record have committed.

```mermaid
sequenceDiagram
    autonumber
    participant Source as Security source
    participant API as FastAPI ingestion
    participant Auth as Source authenticator
    participant DB as PostgreSQL
    participant Worker as Python worker
    participant Normalize as Normalizer
    participant Detect as Detection engine

    Source->>API: POST /api/v1/events/batch
    API->>Auth: Validate source credential and scope
    Auth-->>API: Source + organization context
    API->>API: Validate size, schema and event IDs
    API->>DB: BEGIN
    API->>DB: Insert ingestion batch
    API->>DB: Insert accepted events (idempotent)
    API->>DB: Insert outbox work record
    API->>DB: COMMIT
    DB-->>API: Commit confirmed
    API-->>Source: 202 Accepted + batch ID + counts

    Worker->>DB: Claim pending outbox job
    DB-->>Worker: Claimed job and batch reference
    Worker->>DB: Load bounded events
    Worker->>Normalize: Normalize event records
    Normalize-->>Worker: Canonical event fields + schema version
    Worker->>Detect: Evaluate applicable versioned rules
    Detect->>DB: Persist alert/evidence idempotently
    Worker->>DB: Mark job processed
```

**Reliability requirements:** source-scoped deduplication, atomic event/outbox commit, safe concurrent claiming, bounded retries, idempotent detection side effects, visible terminal failures and clear partial-batch semantics.

## 4. Detection, alert and incident lifecycle

```mermaid
flowchart TD
    EV["Normalized security event"] --> RULE{"Versioned rule matches?"}
    RULE -- "No" --> STORE["Retain event; no alert"]
    RULE -- "Yes" --> FP["Compute alert fingerprint"]
    FP --> EXIST{"Matching open/recent alert exists?"}
    EXIST -- "Yes" --> UPDATE["Update first/last seen and evidence"]
    EXIST -- "No" --> CREATE["Create alert with rule version"]
    UPDATE --> EVID["Link supporting event evidence"]
    CREATE --> EVID
    EVID --> CORR{"Deterministic correlation criteria met?"}
    CORR -- "No" --> QUEUE["Alert queue"]
    CORR -- "Yes" --> CASE["Create or update incident"]
    QUEUE --> ANALYST["Analyst triage"]
    CASE --> ANALYST
    ANALYST --> STATE["Record assignment/status/activity"]
    STATE --> RESOLVE{"Analyst resolves?"}
    RESOLVE -- "No" --> ANALYST
    RESOLVE -- "Yes" --> CLOSED["Resolved / closed with history"]
```

Events are observations. Alerts are outputs of detection. Incidents are analyst-managed cases that group alerts. Keep their persistence and lifecycle separate.

## 5. AI investigation sequence

```mermaid
sequenceDiagram
    autonumber
    actor Analyst
    participant UI as React dashboard
    participant API as FastAPI
    participant Auth as Authorization
    participant Evidence as Evidence pack builder
    participant DB as PostgreSQL
    participant AI as AI investigation service
    participant LLM as Model provider
    participant Validator as Schema and citation validator

    Analyst->>UI: Request investigation for incident
    UI->>API: POST /api/v1/incidents/{id}/investigations
    API->>Auth: Verify user, membership and incident access
    Auth-->>API: Authorized tenant context
    API->>Evidence: Build incident-scoped evidence pack
    Evidence->>DB: Query only tenant-scoped incident, alerts, rules and events
    DB-->>Evidence: Selected records
    Evidence->>Evidence: Allow-list, redact, bound and version evidence
    Evidence-->>AI: Evidence pack + analyst question
    AI->>LLM: Instructions + untrusted evidence data + output schema
    LLM-->>AI: Structured response or refusal/error
    AI->>Validator: Validate schema and cited evidence IDs
    Validator->>Validator: Check every citation against this pack
    Validator-->>AI: Validated response or rejected/flagged output
    AI->>DB: Persist investigation run and evidence references
    AI-->>API: Advisory analysis
    API-->>UI: Summary, observations, hypotheses, unknowns and next steps
    UI-->>Analyst: Display with evidence links and AI label
    Analyst->>UI: Decide next action
```

**Trust rule:** all database retrieval and tenant authorization happen before the model request. The model receives no SQL, database credentials, general search tools, response-action tools or ability to modify incident state.

## 6. AI trust boundaries and threat controls

```mermaid
flowchart LR
    subgraph Untrusted["Untrusted customer telemetry"]
        RAW["Raw event fields: command line, username, URL, headers, logs"]
    end

    subgraph TrustedApp["Trusted Sentinel backend boundary"]
        PARSE["Parse and normalize"]
        AUTHZ["Authorize tenant + incident"]
        SELECT["Allow-list evidence fields"]
        REDACT["Redact secrets / minimize data"]
        BOUND["Bound size, count and token budget"]
        PACK["Versioned evidence pack"]
        VALIDATE["Validate schema and citation IDs"]
        SAFE["Safe text rendering"]
        HUMAN["Analyst decision"]
        CONTROL["No model tools, DB credentials or response actions"]
    end

    subgraph External["External model-provider boundary"]
        MODEL["LLM inference"]
    end

    RAW --> PARSE
    PARSE --> AUTHZ
    AUTHZ --> SELECT --> REDACT --> BOUND --> PACK
    PACK --> MODEL
    MODEL --> VALIDATE --> SAFE --> HUMAN

    CONTROL -.-> MODEL
```

The event text remains untrusted even after normalization. Redaction, tenant authorization, output validation and least privilege are application controls; prompt instructions alone are not security controls.

## 7. Initial database entity relationship diagram

This is the proposed logical MVP ERD. Attribute details and exact database types will be finalized in the SQLAlchemy models and reviewed migrations.

```mermaid
erDiagram
    ORGANIZATIONS ||--o{ MEMBERSHIPS : has
    USERS ||--o{ MEMBERSHIPS : joins
    ORGANIZATIONS ||--o{ SECURITY_SOURCES : owns
    SECURITY_SOURCES ||--o{ SOURCE_CREDENTIALS : authenticates
    ORGANIZATIONS ||--o{ INGESTION_BATCHES : receives
    SECURITY_SOURCES ||--o{ INGESTION_BATCHES : submits
    INGESTION_BATCHES ||--o{ SECURITY_EVENTS : contains
    ORGANIZATIONS ||--o{ SECURITY_EVENTS : owns
    SECURITY_SOURCES ||--o{ SECURITY_EVENTS : emits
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
        timestamptz created_at
    }
    USERS {
        uuid id PK
        string oidc_subject UK
        string email
        timestamptz created_at
    }
    MEMBERSHIPS {
        uuid id PK
        uuid organization_id FK
        uuid user_id FK
        string role
        string status
    }
    SECURITY_SOURCES {
        uuid id PK
        uuid organization_id FK
        string name
        string source_type
        string status
    }
    SOURCE_CREDENTIALS {
        uuid id PK
        uuid source_id FK
        string credential_hash
        timestamptz expires_at
        timestamptz revoked_at
    }
    INGESTION_BATCHES {
        uuid id PK
        uuid organization_id FK
        uuid source_id FK
        string status
        int accepted_count
        int rejected_count
        timestamptz received_at
    }
    SECURITY_EVENTS {
        uuid id PK
        uuid organization_id FK
        uuid source_id FK
        uuid ingestion_batch_id FK
        string external_event_id
        string event_type
        string severity
        timestamptz occurred_at
        timestamptz received_at
        jsonb raw_payload
        jsonb normalized_payload
        string schema_version
    }
    OUTBOX_JOBS {
        uuid id PK
        uuid ingestion_batch_id FK
        string job_type
        string status
        int attempts
        timestamptz available_at
    }
    DETECTION_RULES {
        uuid id PK
        uuid organization_id FK
        string name
        string status
    }
    DETECTION_RULE_VERSIONS {
        uuid id PK
        uuid rule_id FK
        int version
        jsonb definition
        timestamptz created_at
    }
    ALERTS {
        uuid id PK
        uuid organization_id FK
        uuid rule_version_id FK
        string fingerprint
        string severity
        string status
        timestamptz first_seen_at
        timestamptz last_seen_at
    }
    ALERT_EVIDENCE {
        uuid alert_id FK
        uuid event_id FK
        string evidence_role
    }
    INCIDENTS {
        uuid id PK
        uuid organization_id FK
        string title
        string severity
        string status
        uuid assigned_to FK
        timestamptz created_at
    }
    INCIDENT_ALERTS {
        uuid incident_id FK
        uuid alert_id FK
        timestamptz linked_at
    }
    INCIDENT_ACTIVITIES {
        uuid id PK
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
        uuid requested_by FK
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
        uuid ai_run_id FK
        uuid event_id FK
        string evidence_id
    }
```

### ERD constraints to enforce

- All tenant-owned records include `organization_id`.
- Membership is unique on `(organization_id, user_id)`.
- Source credential hashes are unique; plaintext credentials are never persisted.
- Event idempotency is source-scoped and organization-scoped. The initial logical key is `(organization_id, source_id, external_event_id)`; define a separate idempotency ledger if future time partitioning prevents this global uniqueness constraint.
- Detection rule version is immutable after publication; changes create a new version.
- Alert evidence and incident-alert association rows have composite primary/unique keys.
- Incident and alert associations must share the same organization; enforce this in service logic and, where practical, composite foreign-key constraints.
- AI run evidence must reference evidence included in that run's bounded pack.
- Audit records are append-only to normal application roles.
- Use tenant-scoped foreign keys/constraints where needed to prevent cross-organization relationships.

## 8. Tenant authorization flow

```mermaid
sequenceDiagram
    actor User
    participant API as FastAPI
    participant Identity as OIDC verifier
    participant AuthZ as Membership / policy service
    participant DB as PostgreSQL
    User->>API: Request organization resource
    API->>Identity: Verify token signature, issuer, audience, expiry
    Identity-->>API: Verified subject
    API->>AuthZ: Resolve organization membership and role
    AuthZ->>DB: Query membership
    DB-->>AuthZ: Membership + status + role
    AuthZ-->>API: Authorized organization context
    API->>DB: Set transaction-local tenant context
    API->>DB: Execute tenant-scoped resource query
    DB-->>API: Authorized resource rows
    API-->>User: Response
```

Client-supplied organization identifiers are selectors, not proof of access. The server must verify membership for each request and apply tenant scope to every read/write. If PostgreSQL RLS is enabled, use transaction-local context and test connection-pool cleanup so tenant state cannot leak between requests.

## 9. Deployment architecture

```mermaid
flowchart TB
    INTERNET["Internet"]
    WAF["DNS / TLS termination / WAF"]
    WEB["React static frontend"]
    API["Sentinel API container"]
    WORKER["Sentinel worker container"]
    PG[("Managed PostgreSQL - private network")]
    SECRETS["Cloud secret manager"]
    LOGS["Centralized logs / metrics / tracing"]
    LLM["Approved external model API"]

    INTERNET --> WAF
    WAF --> WEB
    WAF --> API
    API --> PG
    WORKER --> PG
    API --> SECRETS
    WORKER --> SECRETS
    API --> LOGS
    WORKER --> LOGS
    API --> LLM
```

For local development, Docker Compose runs API, worker and PostgreSQL. Production should use managed PostgreSQL, private networking, backups/PITR, non-root containers, external secrets, TLS and monitored outbound access to the approved model provider. Kubernetes is not an MVP requirement.

## 10. AI evaluation and release loop

```mermaid
flowchart TD
    DATA["Labelled synthetic incidents"] --> PACK["Evidence pack builder"]
    PACK --> MODEL["Candidate model + prompt version"]
    MODEL --> RESULT["Structured AI response"]
    RESULT --> VALID["Schema + citation validator"]
    VALID --> REVIEW["Human scoring against expected findings"]
    REVIEW --> METRICS["Grounded claims, citation validity, timeline, usefulness, cost"]
    METRICS --> DECISION{"Release gates pass?"}
    DECISION -- "No" --> IMPROVE["Revise evidence selection, prompt or schema"]
    IMPROVE --> MODEL
    DECISION -- "Yes" --> RELEASE["Approve MVP AI workflow"]
```

Minimum tests include benign lookalikes, missing telemetry, delayed events, contradictions, oversized incidents, malformed provider output, invalid citations, and instruction-like strings embedded in log fields. Test prompt injection and cross-tenant access separately.

## 11. Module ownership and interfaces

| Owner | Module boundary | Agreed interface |
|---|---|---|
| Abdulmalik | API, auth, tenant context, DB, evidence queries, worker persistence | Authorized incident evidence service; AI run persistence; validation boundary |
| Fuad | Event schema, normalization, detection rules, alert evidence, correlation | Canonical event contract; rule metadata; synthetic labelled incidents |
| Ibrahim | AI provider adapter, prompt/schema versions, investigation service and UI | Investigation request/response contract; analyst review experience |

The interfaces are shared contracts. The module owner is accountable for implementation, not the sole reviewer.

## 12. Related references

- [Sentinel AI Architecture Decision](AI_ARCHITECTURE.md)
- [Sentinel overall architecture](ARCHITECTURE.md)
- [Sentinel sprint plan](SPRINT_PLAN.md)
