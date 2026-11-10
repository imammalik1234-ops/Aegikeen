# Sentinel Event Contract — Draft

**Status:** Draft for Fuad + Abdulmalik review in Sprint 1. This is not yet a stable public API.

## Required envelope fields

- `event_id`: stable producer-generated identifier (string/UUID as agreed).
- `source_id`: registered Sentinel source identity (derived from source credential where possible; do not trust a body field as authorization).
- `event_type`: namespaced event type mapped to the agreed canonical class.
- `occurred_at`: producer-observed UTC timestamp.
- `received_at`: assigned by Sentinel at ingestion.
- `severity`: canonical Sentinel severity enum.
- `raw_payload`: original source data retained as evidence.
- `normalized_payload`: canonical fields for detection and search.
- `schema_version`: version of the normalization contract.

## Initial event families to decide

1. Authentication: success, failure, account lockout, privilege change.
2. Process/endpoint: process start, suspicious execution, persistence-related activity.
3. Network: connection observed, denied connection, unusual destination.
4. System/audit: configuration change, service change, security control disabled.
5. Cloud/identity: sign-in, role change, API credential or policy change.

## Time and identity rules

- Store timestamps in UTC.
- Distinguish occurrence time from receipt time.
- Deduplication key must be stable and scoped to the registered source/organization.
- Preserve raw input; normalization must be versioned and must not overwrite original evidence.
- Apply maximum body, batch, string and nesting limits.
- Do not place credentials or unnecessary personal data in event payloads.

## Envelope compatibility

Evaluate a CloudEvents-compatible envelope and a selected OCSF class subset. Claim conformance only after explicit conformance tests.
