"""Source authentication and application service wiring, independent of route bodies."""

from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.config import settings
from app.db.session import SessionLocal
from app.modules.ingestion.service import IngestionService
from app.modules.ingestion.validation import IngestionLimits
from app.modules.sources.errors import SourceCredentialError
from app.modules.sources.service import SourceCredentialService, VerifiedSourceCredential
from app.modules.sources.values import EVENTS_INGEST

source_bearer = HTTPBearer(auto_error=False, scheme_name="SourceCredential")


def get_ingestion_limits() -> IngestionLimits:
    return IngestionLimits(
        max_events=settings.ingestion_max_events,
        max_event_bytes=settings.ingestion_max_event_bytes,
        max_payload_bytes=settings.ingestion_max_payload_bytes,
        max_body_bytes=settings.ingestion_max_body_bytes,
    )


def get_credential_service() -> SourceCredentialService:
    return SourceCredentialService(SessionLocal)


def get_ingestion_service(
    limits: Annotated[IngestionLimits, Depends(get_ingestion_limits)],
) -> IngestionService:
    return IngestionService(SessionLocal, max_attempts=settings.outbox_max_attempts, limits=limits)


def authenticate_source(
    request: Request,
    credential: Annotated[HTTPAuthorizationCredentials | None, Depends(source_bearer)],
    service: Annotated[SourceCredentialService, Depends(get_credential_service)],
) -> VerifiedSourceCredential:
    headers = request.headers.getlist("authorization")
    if len(headers) != 1 or credential is None:
        raise SourceCredentialError("SOURCE_CREDENTIAL_INVALID")
    context = service.verify(credential.credentials)
    if EVENTS_INGEST not in context.scopes:
        raise SourceCredentialError("SOURCE_INGESTION_FORBIDDEN")
    return context
