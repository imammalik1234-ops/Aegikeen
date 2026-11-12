# ADR-006: Source credential issuance and verification

**Status:** Accepted
**Date:** 12 November 2026

## Decision

- Generate `snt_v1_` followed by the unpadded Base64URL encoding of 32 bytes from a
  cryptographically secure random source (256 bits of entropy).
- Hash the complete canonical ASCII token with SHA-256. Store exactly the 32 digest
  bytes in the existing unique `credential_hash BYTEA` column. Use no pepper or new
  lookup-selector column. `credential_prefix` contains only the public `snt_v1_`
  version tag, not random secret bytes. Look up by the unique digest index and use
  `hmac.compare_digest` for application-level digest comparison. Reject malformed or
  noncanonical encodings rather than trimming or rewriting secrets.
- Return plaintext only in a successful issuance result after commit. Do not store
  plaintext, include it in repr/log/error output, or return it from verification or
  revocation. The recipient is responsible for securely deploying the issued secret;
  it cannot be retrieved from persistence later.
- The sole initial application scope is `events:ingest`. Require a non-empty scope
  sequence and reject NULL/blank elements, duplicates and every unknown scope,
  including wildcard scopes and `admin:all`. Revalidate persisted scopes during
  verification, because the database intentionally does not enforce this allowlist.
- Issuance requires an explicit `expires_at`: `None` means no time-based expiry.
  Reject naive datetimes, normalize aware values to UTC, and require a supplied
  expiry to be later than issuance. Verification rejects at `now >= expires_at`.
- A suspended organization or disabled source blocks issuance and verification.
  Neither state automatically revokes credentials. Reactivation restores eligibility
  only when the credential remains unrevoked and unexpired.
- Rotation issues a separate replacement credential and permits both credentials
  concurrently. Deploy and verify the replacement, then explicitly revoke the old
  credential. Revocation timestamps `revoked_at`, preserves history, and is idempotent
  without replacing an existing revocation timestamp.

## Authorization boundary

Issuance and revocation accept only a trusted typed source-management principal
produced by the upstream authorization layer. A raw user ID, request-body field or
caller-supplied boolean is not authorization. Creating the principal type alone does
not grant permission: callers must already have authorized source management.

The credential service rechecks the active user and active membership in the same
organization as the source. It does not infer source-management permission from
`owner`, `admin`, `analyst` or `viewer`, and introduces no role grants. Explicit
revocation remains possible during organization suspension/source disablement,
subject to the same authorized-principal and membership requirements.

Verification derives organization, source, credential ID and authorized scopes from
the stored record, never from a client tenant selector. Its returned immutable context
extends the existing ingestion context without changing the ingestion service.

## Transactions and boundaries

Use a fresh shared-factory SQLAlchemy session per operation. Issuance and revocation
commit before returning, with rollback on failure. Verification rechecks organization,
source and credential state under parent-to-child row locks in one transaction and
returns a snapshot of authorization at that operation's time. Reverify each request;
do not cache verified contexts as long-lived authorizations. Verification does not
update optional `last_used_at` bookkeeping.

The service has no HTTP routes, credential transport parser, user login, authorization
grant engine or middleware. The upstream layer owns permission grants and must
construct the trusted principal only after enforcing them. The existing schema is
sufficient; this decision requires no migration or infrastructure dependency.
