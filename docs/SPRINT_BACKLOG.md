# Initial Sprint Backlog

Create one GitHub issue per task when the remote repository is ready. Tasks are intentionally small; split any task that takes more than two focused working days.

| ID | Sprint | Task | Owner | Priority | Acceptance summary |
|---|---|---|---|---|---|
| SNT-01 | 1 | Confirm event/API contracts | All | P0 | Reviewed schema, status/severity enums, timestamp/ID rules |
| SNT-02 | 1 | Backend FastAPI scaffold | Abdulmalik | P0 | App starts; liveness test passes |
| SNT-03 | 1 | PostgreSQL + Docker Compose | Abdulmalik | P0 | Clean clone can start API and DB |
| SNT-04 | 1 | SQLAlchemy + Alembic base | Abdulmalik | P0 | Migration creates/updates baseline schema |
| SNT-05 | 1 | Initial tenant ERD and ADRs | Abdulmalik | P0 | Tenant-owned entities and constraints reviewed |
| SNT-06 | 1 | Event classes and sample fixtures | Fuad | P0 | Agreed schema and representative synthetic events |
| SNT-07 | 1 | Five detection rule specifications | Fuad | P1 | Rule logic, evidence, thresholds and test cases documented |
| SNT-08 | 1 | Frontend shell and design tokens | Ibrahim | P0 | Responsive navigation and app build |
| SNT-09 | 1 | Core screen wireframes | Ibrahim | P0 | Overview, queue and incident detail reviewed |
| SNT-10 | 2 | Organization and membership model | Abdulmalik | P0 | Tenant membership and role checks tested |
| SNT-11 | 2 | Source credential lifecycle | Abdulmalik | P0 | Issue/hash/rotate/revoke source secret |
| SNT-12 | 2 | Batch ingestion endpoint | Abdulmalik | P0 | Authenticated bounded batch accepted atomically |
| SNT-13 | 2 | Idempotency and outbox processing | Abdulmalik | P0 | Replays safe; work survives API acknowledgement |
| SNT-14 | 2 | Event normalizer and fixtures | Fuad | P0 | Normalized records retain raw payload and schema version |
| SNT-15 | 2 | Synthetic attack/event generator | Fuad | P1 | Reproducible benign and suspicious datasets |
| SNT-16 | 2 | Frontend API client and loading states | Ibrahim | P1 | Typed API client, error/empty/loading states |
| SNT-17 | 3 | Worker dispatcher and retry logic | Abdulmalik | P0 | Claim, process, retry and terminal failure path tested |
| SNT-18 | 3 | Detection rules v1 | Fuad | P0 | Three or more deterministic rules with regression tests |
| SNT-19 | 3 | Alert evidence and correlation | Fuad | P0 | Alert fingerprints and event evidence traceability |
| SNT-20 | 3 | Incident lifecycle API | Abdulmalik | P0 | Assign, acknowledge, resolve and activity history |
| SNT-21 | 3 | Overview and alert queue UI | Ibrahim | P0 | Analyst can scan/filter/prioritize alerts |
| SNT-22 | 3 | Incident detail and timeline UI | Ibrahim | P0 | Analyst can inspect evidence and update incident |
| SNT-23 | 3 | Evidence-grounded AI investigation | Ibrahim | P1 | Claims cite evidence IDs; no actions; fallback works |
| SNT-24 | 4 | Tenant/security acceptance suite | Abdulmalik | P0 | Cross-tenant, auth, secret and access tests pass |
| SNT-25 | 4 | Detection evaluation report | Fuad | P0 | Precision/false-positive review on labelled scenarios |
| SNT-26 | 4 | AI prompt-injection test corpus | Ibrahim | P1 | Attacker-controlled log strings tested; safe output validated |
| SNT-27 | 4 | Observability and failure states | Abdulmalik | P1 | Correlation IDs, health/readiness, worker failures visible |
| SNT-28 | 4 | Performance/load test | All | P1 | Baseline throughput, p95 latency and processing lag reported |
| SNT-29 | 4 | Deployment and restore runbook | Abdulmalik | P0 | Clean deploy and backup restore steps verified |
| SNT-30 | 4 | Demo script and release checklist | All | P0 | End-to-end demo repeatable from synthetic data |\n| SNT-31 | 1 | Review and approve AI architecture and system diagrams | All | P0 | Team signs off on AI boundaries, model evaluation plan, evidence flow and diagrams |
