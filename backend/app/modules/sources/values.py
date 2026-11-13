from typing import Final, Literal

SourceStatus = Literal["active", "disabled"]
CredentialScope = Literal["events:ingest"]
EVENTS_INGEST: Final[CredentialScope] = "events:ingest"
ALLOWED_CREDENTIAL_SCOPES: Final[frozenset[CredentialScope]] = frozenset({EVENTS_INGEST})
