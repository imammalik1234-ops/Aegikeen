# ADR-004: Separate events, alerts and incidents

**Status:** Accepted for MVP  
**Date:** 12 November 2026  
**Owners:** Backend/platform and event intelligence

## Context

A raw security observation, the output of a detection rule and an analyst's investigation case have different meanings and lifecycles. Combining them in one record would make evidence mutable, blur rule decisions with analyst state and make AI output difficult to govern.

## Decision

- **Security event:** immutable source observation, with raw payload, timestamps, source identity and normalized representation.
- **Alert:** deterministic output of an exact published rule version, with rule-defined severity, fingerprint/window and evidence links to events.
- **Incident:** analyst-managed case that groups one or more alerts and stores assignment, status and activity history.
- **AI investigation run:** versioned, advisory analysis of a bounded evidence pack, stored separately with provider/model metadata and exact event references.

A source event never directly becomes an alert without a detection result. An alert's severity is set by the deterministic rule version. An incident's severity may be elevated by an authorized analyst under documented workflow rules, but AI cannot change it. AI findings never overwrite event, alert or incident fields.

## Consequences

The model has more tables and joins, but supports traceability, rule-version reproducibility, analyst workflow and evidence validation. Alert-to-incident grouping can be deterministic and reviewed independently from rule evaluation.

## Rejected alternatives

- One generic `security_records` table: loses domain-specific constraints and lifecycle semantics.
- Treat incidents as alerts with extra columns: conflates detection and case management.
- Store AI summaries directly on incidents: loses model/prompt/evidence provenance and risks overwriting canonical state.

## Acceptance checks

- Every alert references one exact rule version.
- Every alert evidence link resolves to an event in the same organization.
- Incident grouping links alerts without rewriting them.
- Incident state changes create activity history.
- AI runs and citations reference only the authorized evidence pack and cannot mutate detection verdicts or analyst lifecycle state.
