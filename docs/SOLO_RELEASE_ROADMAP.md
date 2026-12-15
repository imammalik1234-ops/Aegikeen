# Sentinel — Solo Professional Release Roadmap

**Status:** Proposed working plan  
**Plan date:** 15 December 2026  
**Repository:** Private; keep private throughout development  
**Project mode:** Solo development  
**Release strategy:** Portfolio-quality MVP first, production-readiness hardening second

## 1. Direction

Continue in the existing repository. Do not restart the project or discard merged backend work.

The existing `main` branch is the source of truth. The backend foundation is integrated and has passed the recorded CI gates. The next objective is to turn that foundation into a complete, coherent product demonstration.

Sentinel is a security monitoring and incident investigation platform. Its MVP workflow is:

1. A security source submits synthetic security events.
2. Sentinel validates, stores and normalizes those events.
3. Deterministic, explainable rules identify suspicious patterns.
4. Sentinel creates alerts linked to supporting event evidence.
5. Related alerts can be grouped into an incident.
6. An analyst reviews the alert and investigates the incident in the web application.
7. AI may produce a bounded, evidence-cited explanation and investigative suggestions. The analyst retains decision authority.

This is a focused SIEM-style MVP, not a claim of parity with commercial SIEM products and not the Microsoft Sentinel product.

## 2. Release strategy: two distinct gates

### Gate A — Professional portfolio MVP

Target: **1 February 2027**, subject to acceptance criteria.

The portfolio release must demonstrate a reliable end-to-end workflow using synthetic data. It must have a coherent visual identity, a usable analyst interface, reproducible setup instructions, meaningful automated tests, architecture documentation and a recorded demonstration.

A portfolio release may be clearly labelled as an MVP and may document limitations. It must not claim production readiness, real customer deployment, OIDC completion, or live detection capabilities that have not been implemented and tested.

### Gate B — Production-readiness track

Target planning window: **2–20 February 2027**, subject to threat-model findings and operational decisions.

Production readiness is a separate gate. It requires verified human authentication and authorization, deployment security, secrets management, backup/restore operations, monitoring, tenant-isolation acceptance and an operational support model. Passing the portfolio MVP gate does not automatically satisfy this gate.

## 3. Phase 0 — Repository stabilization and release foundation

**Target window: 15–19 December 2026**

### Objectives

- Preserve the existing repository, merged commits, migrations, CI history and recovery archives.
- Keep the repository private.
- Establish a clear solo ownership and issue-tracking model.
- Remove stale project-management ambiguity without deleting useful engineering history.
- Establish one canonical documentation structure and a clean next-work sequence.

### Tasks

1. Confirm `main` is current and its latest CI passes.
2. Record a known-good backend baseline tag or release marker only after verifying the exact current `main` SHA and confirming the tag name is unused.
3. Audit every remote branch. Delete only branches whose changes are fully merged or otherwise confirmed redundant. Preserve branches containing unique work until that work is incorporated or deliberately archived.
4. Resolve open PR #31 after comparing its one-line CI change with `main`; close it as superseded only if the change is already present.
5. Review PR #33's AI architecture proposal. Preserve its useful research and diagrams. Reconcile stale assumptions, model/pricing references, schema proposals and architecture statements before deciding whether to merge or close it.
6. Consolidate `docs/DECISIONS/` and `docs/decisions/` into one canonical lowercase `docs/decisions/` directory. Check links and preserve distinct ADR content; do not overwrite same-named files without a content comparison.
7. Update the root README, sprint plan, backlog, contribution guide and handover documents to remove the former three-person ownership model and expired November–December dates.
8. Retain the original GitHub issue history. Reassign relevant open work to the repository owner and split/relabel work only when necessary. Do not bulk-close issues merely to make the board look clean.
9. Keep the two accidental pager artifacts and the verified recovery archive untouched until a separate explicit cleanup decision.
10. Decide on a distinctive product name before any public launch. Continue using Sentinel as the private working name until a replacement is selected and checked.

### Exit criteria

- The repository remains private and `main` is the integration branch.
- A verified backend baseline is recorded.
- Open PRs and remote branches have a documented disposition.
- Documentation has one canonical ADR location and no obsolete team schedule presented as current.
- Open issues are understandable, correctly owned and ordered by the solo roadmap.
- No useful code, commits, recovery material or issue history has been discarded.

## 4. Phase 1 — Event intelligence and deterministic detection

**Target window: 20 December 2026 – 4 January 2027**

### Objectives

Turn the existing accepted-event pipeline into useful security intelligence.

### Work

- Finalize the v1 authentication, process and network event classes and synthetic fixtures.
- Implement raw-to-normalized mappings while preserving original payloads and schema versions.
- Build a deterministic synthetic event/attack generator with reproducible seeds and labelled benign/suspicious scenarios.
- Implement at least three high-quality deterministic detection rules; target five only if their input quality, rationale and false-positive behaviour are defensible.
- Give each rule explicit required fields, thresholds/time windows, version, severity rationale and evidence requirements.
- Persist alerts with stable fingerprints and traceable event evidence.
- Implement deterministic alert grouping/correlation required by the MVP.
- Integrate the production worker handler with the real normalizer/detection path. Do not leave a fake or placeholder handler registered as production-ready.

### Exit criteria

- Fixed input and rule version produce repeatable results.
- Matching and non-matching tests exist for every rule.
- Alerts identify the rule/version and exact supporting event records.
- Duplicate processing does not create duplicate alert side effects.
- Benign and suspicious fixtures support a basic false-positive review.
- The synthetic demonstration can be replayed from a clean environment.

## 5. Phase 2 — Professional analyst frontend

**Target window: 5–16 January 2027**

### Objectives

Replace the placeholder scaffold with a coherent, functional analyst application.

### Required screens

1. **Overview:** open incidents, high-priority alerts, recent activity, processing health and honest stale/degraded states.
2. **Alert Queue:** searchable/filterable alert list, severity, time, rule, source, status and evidence summary.
3. **Incident Detail:** incident narrative, status/owner, linked alerts, event evidence, timeline and analyst actions.

### Work

- Establish a distinctive visual system: typography, spacing, colour tokens, reusable components, icons and responsive behaviour.
- Implement accessible navigation and clear loading, empty, error, stale and disconnected states.
- Connect screens to the real API through a typed API client.
- Keep filters/sorting shareable in URL parameters where appropriate.
- Display event and model-generated text safely; do not render untrusted content as executable HTML.
- Keep demo data clearly identified as synthetic. Do not show invented operational metrics as live results.

### Exit criteria

- The three core screens work with the backend API or an explicitly labelled deterministic demo mode.
- Core navigation works on desktop and mobile.
- Keyboard navigation and basic accessibility checks pass.
- Loading, empty, error and degraded states are tested.
- No placeholder metrics are presented as actual security telemetry.

## 6. Phase 3 — Evidence-grounded AI investigation

**Target window: 17–24 January 2027**

### Objectives

Deliver a narrow AI investigation assistant that is useful, testable and safe.

### Work

- Build a server-controlled, tenant-authorized, bounded evidence pack for one incident.
- Redact secrets and minimize personal data before provider submission.
- Use a provider adapter; keep provider-specific SDK code outside domain logic.
- Define a strict structured report: summary, observations, hypotheses, unknowns, timeline and suggested read-only investigative steps.
- Validate every evidence citation against the exact evidence pack.
- Treat telemetry as untrusted input and test prompt-injection strings in event data.
- Do not expose database access, tools, shell, network actions or autonomous response operations to the model.
- Record provider/model/prompt/schema versions, latency and token usage without logging secrets.
- Keep the incident workflow usable when AI is unavailable.

### Exit criteria

- Every factual claim has valid evidence references or is rejected/flagged.
- Facts, hypotheses and unknowns are visibly distinct.
- Prompt-injection tests do not enable tools or actions.
- AI failures do not break core incident workflows.
- A deterministic mock/provider mode supports a repeatable demo without requiring a live model provider.

## 7. Phase 4 — Portfolio MVP acceptance and release

**Target window: 25 January – 1 February 2027**

### Work

- Run the full backend suite against supported Python versions and PostgreSQL.
- Run frontend type checks, lint and production build.
- Run migration upgrade/downgrade checks against disposable databases.
- Verify cross-tenant denial, credential revocation, idempotency, worker retries/recovery and incident concurrency.
- Run a clean Compose deployment and end-to-end synthetic scenario.
- Verify backup/restore procedure in an isolated environment.
- Check accessibility, keyboard navigation, responsive layouts and safe rendering.
- Remove debug code, misleading placeholders and stale documentation.
- Produce architecture diagrams, setup instructions, known limitations, test/evaluation report and a concise demonstration video/script.
- Choose and verify a distinctive public product name before changing repository identity or branding.
- Keep the repository private until the release checklist is accepted; then make a deliberate public-release decision.

### Portfolio MVP acceptance

A clean environment can run a synthetic security scenario from event submission through normalization, detection, evidence-backed alert, incident investigation and AI-assisted explanation. The system reports limitations honestly and has repeatable tests and setup documentation.

## 8. Phase 5 — Production-readiness hardening

**Target planning window: 2–20 February 2027**

This phase is not implied by a successful portfolio MVP.

Required work includes:

- Select and integrate a verified OIDC issuer with issuer, audience, signature, expiry and claims validation.
- Approve and document a human authorization policy. Do not infer permissions from role names.
- Enforce object-level authorization and cross-tenant access controls on all analyst routes.
- Evaluate PostgreSQL RLS as defense in depth and test transaction-local tenant context if adopted.
- Configure HTTPS/TLS termination, private database networking, managed secrets and least-privilege runtime permissions.
- Establish scheduled/off-host backups, retention, restore drills and recovery objectives.
- Add production rate limiting, monitoring, alerting and operational failure visibility.
- Run threat modelling, dependency/security scanning and load tests.
- Define data retention, privacy, provider data handling and incident-response procedures.
- Conduct a production deployment review before accepting real customer telemetry.

### Exit criteria

No production claim until authentication, authorization, tenant isolation, deployment security, data handling, backup/restore and operational monitoring have been verified in the intended environment.

## 9. Solo operating model

- **Repository:** one private repository; `main` remains protected as the integration branch.
- **Work:** one active feature branch at a time, named for the GitHub issue.
- **Issues:** one accountable owner (the repository owner) for all solo work; tasks split into bounded deliverables.
- **Commits:** commit at stable checkpoints, especially after migrations, schema changes and major working milestones.
- **Backups:** preserve the existing recovery archive; make periodic verified source backups before risky Git operations.
- **Pull requests:** use focused PRs even when working solo where they improve reviewability and CI evidence. Do not create unnecessary branch or PR complexity.
- **Verification:** tests and CI must pass before merging to `main).
- **Scope:** no microservices, Kubernetes, Kafka, general-purpose ML anomaly detection or autonomous response actions in this release.
- **Evidence:** never claim a feature, performance result, security guarantee or production readiness without test or deployment evidence.

## 10. Immediate Phase 0 checklist

- [ ] Confirm current `main` SHA and latest CI.
- [ ] Record verified backend baseline.
- [ ] Compare and resolve PR #31.
- [ ] Review, update and resolve PR #33 without discarding useful design artefacts.
- [ ] Audit and classify all six remote branches.
- [ ] Consolidate ADR directories with link checks.
- [ ] Update team/ownership and expired-date references.
- [ ] Rebuild the issue board around the solo roadmap.
- [ ] Confirm private visibility and collaborator permissions.
- [ ] Decide product naming process before public release.

**Current status:** This roadmap is a proposed plan. Completion of individual phases must be evidenced and recorded; publishing this document does not imply that Phase 0 cleanup or any later phase is complete.
