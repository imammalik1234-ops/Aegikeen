# ADR-007: Incident authorization, alert references and concurrent updates

**Status:** Accepted implementation boundary; human policy and alert adapter pending team integration
**Date:** 13 November 2026

## Decision

Authentication and authorization are distinct. `VerifiedHumanIdentity` is an
upstream OIDC handoff, not a permission grant. No OIDC verifier currently exists:
issuer, audience, signature and relevant claims must be verified before producing
this identity. `IncidentAuthorizationProvider` evaluates approved policy and
returns an explicitly authorized `IncidentPrincipal` with read/write grants
bound to the verified user's organization membership and its current role.

No mapping from owner/admin/analyst/viewer to incident grants has been approved.
Role names confer no permissions in these services. Default HTTP dependencies
deny access until real identity and policy providers are connected; source Bearer
credentials, raw user IDs, request headers and booleans never authorize humans.
The service rechecks active organization, user, membership, current role binding,
and the explicit operation grant within every transaction.

Source management retains ADR-006's already-authorized principal boundary and
active membership recheck; it does not infer permissions from roles.

Incidents own three tables, not an Alert model. Fuad owns alert persistence and
production detection. `AlertReader.require_alerts` must read tenant-scoped live
alerts with locks in the incident's transaction. Incident creation/linking rejects
missing/cross-tenant references and derives severity from verified alert records.
The default adapter rejects creation/linking. No fake alerts/processor are deployed.

Migration 0004 creates incidents, incident-alert links and activities with tenant
composite foreign keys to incidents/memberships. There is deliberately no FK to a
nonexistent alert table. When Fuad supplies `alerts(organization_id,id)`, add and
validate the composite alert FK in a coordinated migration BEFORE enabling the
production alert adapter. Until then direct SQL link integrity against alerts is
not enforced, and production incident creation remains unavailable.

Mutations require `expected_version`, lock the incident, compare the version and
increment it atomically with one activity row. Stale edits return 409. Versioned
activity is the analyst audit trail; notes are stored only there and are not logged.
No generic audit service for unrelated resources is implied.

Acknowledgement is `open -> investigating`. Resolution accepts open/investigating.
Closing requires resolved. Reopening resolved/closed returns open and clears
resolution time. Every successful mutation records actor, time and structured
details; failure rolls back both case and history.

The existing metadata naming convention is retained: core unique constraints have
explicit names, tests show no collision and migrations match metadata. The older
recovery buffer's composite-column convention does not justify renaming deployed
constraints.

## Consequences and remaining decisions

The incident side can be integration-tested without duplicating detection.
SNT-10/20/24 remain integration-limited until the team supplies approved policy,
a verified OIDC provider, and Fuad's stable alert persistence/adapter/FK migration.
User acceptance and teammate reviews are separate gates; code existence does not
close issues.
