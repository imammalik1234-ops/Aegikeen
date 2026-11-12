"""Source credential lifecycle, independent of HTTP and credential transport."""

import hmac
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.db.models import Membership, Organization, SecuritySource, SourceCredential, User
from app.modules.identity.principals import AuthorizedSourceManagementPrincipal
from app.modules.ingestion.service import VerifiedSourceContext
from app.modules.sources.errors import SourceCredentialError
from app.modules.sources.tokens import TOKEN_PREFIX, credential_digest, generate_token
from app.modules.sources.validation import normalize_expiry, validate_scopes
from app.modules.sources.values import CredentialScope


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class IssuedSourceCredential:
    credential_id: UUID
    organization_id: UUID
    source_id: UUID
    scopes: frozenset[CredentialScope]
    expires_at: datetime | None
    secret: str = field(repr=False, compare=False)


@dataclass(frozen=True)
class VerifiedSourceCredential(VerifiedSourceContext):
    credential_id: UUID
    scopes: frozenset[CredentialScope]


class SourceCredentialService:
    def __init__(
        self, session_factory: Callable[[], Session], *, clock: Callable[[], datetime] = utc_now
    ) -> None:
        self._sessions = session_factory
        self._clock = clock

    def _now(self) -> datetime:
        instant = normalize_expiry(self._clock())
        if instant is None:
            raise ValueError("Credential service clock must return an aware datetime")
        return instant

    @staticmethod
    def _principal(principal: AuthorizedSourceManagementPrincipal) -> None:
        if not isinstance(principal, AuthorizedSourceManagementPrincipal):
            raise SourceCredentialError("CREDENTIAL_MANAGEMENT_FORBIDDEN")

    @staticmethod
    def _organization(session: Session, organization_id: UUID, *, active: bool) -> None:
        status = session.scalar(
            select(Organization.status)
            .where(Organization.id == organization_id)
            .with_for_update(read=True)
        )
        if status is None or (active and status != "active"):
            raise SourceCredentialError("SOURCE_INGESTION_FORBIDDEN")

    @staticmethod
    def _source(session: Session, organization_id: UUID, source_id: UUID, *, active: bool) -> None:
        status = session.scalar(
            select(SecuritySource.status)
            .where(
                SecuritySource.organization_id == organization_id, SecuritySource.id == source_id
            )
            .with_for_update(read=True)
        )
        if status is None or (active and status != "active"):
            raise SourceCredentialError("SOURCE_INGESTION_FORBIDDEN")

    @staticmethod
    def _membership(session: Session, principal: AuthorizedSourceManagementPrincipal) -> None:
        user = session.scalar(
            select(User.status).where(User.id == principal.user_id).with_for_update(read=True)
        )
        membership = session.scalar(
            select(Membership.status)
            .where(
                Membership.organization_id == principal.organization_id,
                Membership.user_id == principal.user_id,
            )
            .with_for_update(read=True)
        )
        if user != "active" or membership != "active":
            raise SourceCredentialError("CREDENTIAL_MANAGEMENT_FORBIDDEN")

    def issue(
        self,
        principal: AuthorizedSourceManagementPrincipal,
        source_id: UUID,
        *,
        scopes: Sequence[str],
        expires_at: datetime | None,
    ) -> IssuedSourceCredential:
        self._principal(principal)
        authorized_scopes = validate_scopes(scopes)
        expiry = normalize_expiry(expires_at)
        try:
            with self._sessions() as session, session.begin():
                self._organization(session, principal.organization_id, active=True)
                self._membership(session, principal)
                self._source(session, principal.organization_id, source_id, active=True)
                now = self._now()
                if expiry is not None and expiry <= now:
                    raise SourceCredentialError("CREDENTIAL_EXPIRY_INVALID")
                generated = generate_token()
                credential_id = session.scalar(
                    SourceCredential.__table__.insert()
                    .values(
                        organization_id=principal.organization_id,
                        source_id=source_id,
                        credential_prefix=TOKEN_PREFIX,
                        credential_hash=generated.digest,
                        scopes=sorted(authorized_scopes),
                        expires_at=expiry,
                        created_at=now,
                    )
                    .returning(SourceCredential.id)
                )
                issued = IssuedSourceCredential(
                    credential_id,
                    principal.organization_id,
                    source_id,
                    authorized_scopes,
                    expiry,
                    generated.secret,
                )
            # No plaintext is returned on insertion, flush, or commit failure.
            return issued
        except SQLAlchemyError:
            raise SourceCredentialError("CREDENTIAL_STORAGE_UNAVAILABLE") from None

    def verify(self, token: str) -> VerifiedSourceCredential:
        digest = credential_digest(token)
        try:
            with self._sessions() as session, session.begin():
                # Resolve identity by the existing unique binary digest index. This first
                # read is only a locator; authorization follows locked re-reads below.
                locator = session.execute(
                    select(
                        SourceCredential.id,
                        SourceCredential.organization_id,
                        SourceCredential.source_id,
                    ).where(SourceCredential.credential_hash == digest)
                ).one_or_none()
                if locator is None:
                    hmac.compare_digest(digest, bytes(32))
                    raise SourceCredentialError("SOURCE_CREDENTIAL_INVALID")
                # Use a consistent parent -> child lock order for verify and revoke.
                self._organization(session, locator.organization_id, active=True)
                self._source(session, locator.organization_id, locator.source_id, active=True)
                credential = session.execute(
                    select(SourceCredential.__table__)
                    .where(
                        SourceCredential.id == locator.id,
                        SourceCredential.organization_id == locator.organization_id,
                        SourceCredential.source_id == locator.source_id,
                    )
                    .with_for_update(read=True)
                ).one_or_none()
                if credential is None or not hmac.compare_digest(
                    digest, credential.credential_hash
                ):
                    raise SourceCredentialError("SOURCE_CREDENTIAL_INVALID")
                now = self._now()
                if credential.revoked_at is not None or (
                    credential.expires_at is not None and now >= credential.expires_at
                ):
                    raise SourceCredentialError("SOURCE_CREDENTIAL_INVALID")
                try:
                    scopes = validate_scopes(credential.scopes)
                except SourceCredentialError:
                    raise SourceCredentialError("SOURCE_INGESTION_FORBIDDEN") from None
                verified = VerifiedSourceCredential(
                    credential.organization_id, credential.source_id, credential.id, scopes
                )
            return verified
        except SQLAlchemyError:
            raise SourceCredentialError("CREDENTIAL_STORAGE_UNAVAILABLE") from None

    def revoke(
        self, principal: AuthorizedSourceManagementPrincipal, source_id: UUID, credential_id: UUID
    ) -> None:
        self._principal(principal)
        try:
            with self._sessions() as session, session.begin():
                # Suspension/disablement blocks issuance and verification, not explicit
                # revocation. Membership and source ownership are still mandatory.
                self._organization(session, principal.organization_id, active=False)
                self._membership(session, principal)
                self._source(session, principal.organization_id, source_id, active=False)
                credential = session.execute(
                    select(SourceCredential.id, SourceCredential.revoked_at)
                    .where(
                        SourceCredential.organization_id == principal.organization_id,
                        SourceCredential.source_id == source_id,
                        SourceCredential.id == credential_id,
                    )
                    .with_for_update()
                ).one_or_none()
                if credential is None:
                    raise SourceCredentialError("SOURCE_CREDENTIAL_INVALID")
                if credential.revoked_at is None:
                    session.execute(
                        update(SourceCredential)
                        .where(
                            SourceCredential.organization_id == principal.organization_id,
                            SourceCredential.source_id == source_id,
                            SourceCredential.id == credential_id,
                        )
                        .values(revoked_at=self._now())
                    )
        except SQLAlchemyError:
            raise SourceCredentialError("CREDENTIAL_STORAGE_UNAVAILABLE") from None
