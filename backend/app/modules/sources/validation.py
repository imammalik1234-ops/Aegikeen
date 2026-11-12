from collections.abc import Sequence
from datetime import UTC, datetime

from app.modules.sources.errors import SourceCredentialError
from app.modules.sources.values import ALLOWED_CREDENTIAL_SCOPES, CredentialScope


def validate_scopes(scopes: Sequence[str]) -> frozenset[CredentialScope]:
    if not isinstance(scopes, Sequence) or isinstance(scopes, (str, bytes)) or not scopes:
        raise SourceCredentialError("CREDENTIAL_SCOPES_INVALID")
    if any(
        not isinstance(scope, str) or scope not in ALLOWED_CREDENTIAL_SCOPES for scope in scopes
    ):
        raise SourceCredentialError("CREDENTIAL_SCOPES_INVALID")
    if len(set(scopes)) != len(scopes):
        raise SourceCredentialError("CREDENTIAL_SCOPES_INVALID")
    return frozenset(scopes)


def normalize_expiry(expires_at: datetime | None) -> datetime | None:
    if expires_at is None:
        return None
    if (
        not isinstance(expires_at, datetime)
        or expires_at.tzinfo is None
        or expires_at.utcoffset() is None
    ):
        raise SourceCredentialError("CREDENTIAL_EXPIRY_INVALID")
    try:
        return expires_at.astimezone(UTC)
    except (ValueError, OverflowError):
        raise SourceCredentialError("CREDENTIAL_EXPIRY_INVALID") from None
