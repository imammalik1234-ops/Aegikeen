# Incident API v1

**Status:** Incident implementation tested using explicit test providers.
Production human authentication/authorization and alerts are not connected.
All production human routes deny access by default.

Prefix: `/api/v1/incidents`. Identity/organization/grants must come from verified
server-side providers, never from request bodies or tenant/user headers. Source
credentials do not authorize these routes. See [ADR-007](decisions/ADR-007-incident-integration-boundaries.md).

| Method/path | Request | Behavior |
|---|---|---|
| POST collection | title (1?200), alert_ids (1?100 distinct UUIDs), optional description (?10,000), assigned_to_user_id | Create from validated same-tenant alerts; 201 |
| GET collection | limit (1?100, default 50), optional opaque cursor (?256) | items, next_cursor; ascending created_at/UUID |
| GET /{id} | UUID path | Scoped incident or 404 |
| PUT /{id}/assignment | expected_version, assigned_to_user_id (UUID or null) | Assign/reassign/unassign active same-tenant user |
| POST /{id}/acknowledge | expected_version | open ? investigating |
| PUT /{id}/status | expected_version, status | Validated lifecycle transition |
| POST /{id}/notes | expected_version, note (1?10,000 nonblank) | Append analyst note |
| POST /{id}/alerts | expected_version, alert_id | Validate/link another alert; severity can increase |
| GET /{id}/activities | after_version (?0, default 0), limit (1?100) | items, next_after_version |

All request bodies reject extra fields. `expected_version` is a positive integer;
booleans and coercible strings are rejected. Successful mutations return the new
incident; the client must use its version on the next mutation. Authentication and
authorization dependencies run before business operations. Read and write grants
are explicit provider results, not inferred from membership roles.

Response fields: id, title, description, severity, status, assigned_to_user_id,
version, created_at, updated_at, resolved_at, alert_ids. Times are UTC with Z.
Severity is the maximum of verified linked-alert severities; clients cannot set it.
Activities include id, actor_user_id, action, details, version, created_at.
Activity is append-only through application paths and paginated by monotonic version.

Lifecycle: open ? investigating/resolved; investigating ? resolved;
resolved ? closed/open; closed ? open. Closing before resolution, repeating a
transition and unrecognized states are rejected. Assignment does not itself
acknowledge a case. Reopening clears resolved_at; closing retains it.

Errors use the shared problem envelope with matching X-Request-ID/request_id.
Validation errors omit submitted values (including note text).

| HTTP | Code |
|---|---|
| 403 | INCIDENT_FORBIDDEN (missing explicit grant, inactive identity/membership, stale role binding) |
| 404 | INCIDENT_NOT_FOUND, ALERT_NOT_FOUND (includes inaccessible tenant IDs) |
| 409 | INCIDENT_VERSION_CONFLICT, INCIDENT_TRANSITION_INVALID, INCIDENT_ALERT_ALREADY_LINKED |
| 422 | INCIDENT_INVALID, INCIDENT_ASSIGNEE_INVALID |
| 503 | HUMAN_IDENTITY_UNAVAILABLE, HUMAN_AUTHORIZATION_UNAVAILABLE, ALERT_INTEGRATION_UNAVAILABLE, INCIDENT_UNAVAILABLE |
| 500 | INTERNAL_ERROR (fixed safe detail) |

The OpenAPI document includes request/incident response shapes and shared problems.
Fuad's adapter must use the service's transaction and lock verified alert
references until commit. No alert persistence model, production detection results,
OIDC verifier or role-permission policy is supplied by this incident implementation.
