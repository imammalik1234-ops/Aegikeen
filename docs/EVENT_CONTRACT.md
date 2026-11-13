# Sentinel Event Contract v1

**Status:** Accepted ingestion boundary; normalization and detection integration pending.

Sources send `{"events": [...]}` to `POST /api/v1/events/batch` with a source
Bearer credential and an `Idempotency-Key`. Each event has exactly these fields:

| Field | Ownership and validation |
|---|---|
| `schema_version` | Exactly `1.0` |
| `external_event_id` | Nonempty producer identifier, at most 255 characters; scoped to authenticated source and organization |
| `event_class` | `authentication`, `process`, or `network` |
| `event_type` | An allowlisted type matching the class |
| `occurred_at` | RFC 3339 with explicit offset; normalized to UTC |
| `payload` | Extensible JSON object with source observations |

Other envelope fields are rejected. Sources must not submit `organization_id`,
`source_id`, internal `event_id`, `received_at`, `severity`, `raw_payload`, or
`normalized_payload` as envelope fields. Vendor-specific severity inside
`payload` is informational; only deterministic versioned rules assign Sentinel
alert severity. AI cannot assign severity or change workflow state.

Verified credentials determine organization/source identity. Sentinel assigns
internal event IDs and receipt timestamps. Persistence retains the validated
envelope as `raw_payload`; the normalizer writes `normalized_payload` separately.

Current allowlisted types:

- Authentication: `authentication.login.succeeded`, `authentication.login.failed`, `authentication.mfa.failed`.
- Process: `process.started`, `process.terminated`.
- Network: `network.connection.allowed`, `network.connection.denied`, `network.dns.query`.

Batches are atomic, bounded to 100 events and 1 MiB. Each compact UTF-8 event and
payload is bounded to 256 KiB. Deployments may lower these ceilings. Sorted-key,
compact UTF-8 JSON with UTC-normalized occurrence time feeds SHA-256 hashes.
Exact retries do not duplicate events/outbox work; conflicting identities reject
the entire transaction.

See [API contracts](API_CONTRACTS.md), [JSON schema](contracts/event-v1.schema.json),
and [examples](contracts/examples/). These describe the same strict ingress
contract exposed by OpenAPI. Class-specific normalization remains Fuad's
responsibility. No CloudEvents or OCSF conformance is claimed.
