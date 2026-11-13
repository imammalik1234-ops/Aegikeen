"""Approved v1 opaque token format and SHA-256 digest representation."""

import base64
import hashlib
import re
import secrets
from dataclasses import dataclass, field
from typing import Final

from app.modules.sources.errors import SourceCredentialError

TOKEN_PREFIX: Final = "snt_v1_"
TOKEN_RANDOM_BYTES: Final = 32
TOKEN_PATTERN = re.compile(r"snt_v1_[A-Za-z0-9_-]{43}\Z")


@dataclass(frozen=True)
class GeneratedToken:
    secret: str = field(repr=False)
    digest: bytes = field(repr=False)


def generate_token() -> GeneratedToken:
    random_bytes = secrets.token_bytes(TOKEN_RANDOM_BYTES)
    encoded = base64.urlsafe_b64encode(random_bytes).rstrip(b"=").decode("ascii")
    secret = TOKEN_PREFIX + encoded
    return GeneratedToken(secret, hashlib.sha256(secret.encode("ascii")).digest())


def credential_digest(token: str) -> bytes:
    """Accept only canonical v1 tokens; do not trim or normalize submitted secrets."""
    if not isinstance(token, str) or len(token) != 50 or TOKEN_PATTERN.fullmatch(token) is None:
        raise SourceCredentialError("SOURCE_CREDENTIAL_INVALID")
    payload = token[len(TOKEN_PREFIX) :]
    decoded = base64.urlsafe_b64decode(payload + "=")
    if (
        len(decoded) != TOKEN_RANDOM_BYTES
        or base64.urlsafe_b64encode(decoded).rstrip(b"=").decode("ascii") != payload
    ):
        raise SourceCredentialError("SOURCE_CREDENTIAL_INVALID")
    return hashlib.sha256(token.encode("ascii")).digest()
