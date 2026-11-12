"""HTTP-only errors and fixed public problem descriptions."""

from dataclasses import dataclass

from starlette.responses import JSONResponse

from app.modules.incidents.contracts import IncidentError
from app.modules.ingestion.errors import IngestionError
from app.modules.sources.errors import SourceCredentialError


class AdapterError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class UpstreamRateLimited(AdapterError):
    """An upstream limiter supplies the condition AND its retry delay; no local policy."""

    def __init__(self, retry_after: int) -> None:
        if type(retry_after) is not int or retry_after < 0:
            raise ValueError("An upstream rate limit requires a nonnegative retry delay")
        super().__init__("RATE_LIMITED")
        self.retry_after = retry_after


@dataclass(frozen=True)
class Problem:
    status: int
    slug: str
    title: str
    detail: str


PROBLEMS = {
    "HUMAN_AUTHORIZATION_UNAVAILABLE": Problem(
        503,
        "authorization-unavailable",
        "Authorization integration unavailable",
        "Human authorization policy is not connected.",
    ),
    "HUMAN_IDENTITY_UNAVAILABLE": Problem(
        503,
        "identity-unavailable",
        "Identity integration unavailable",
        "Human identity and permission verification is not connected.",
    ),
    "ALERT_INTEGRATION_UNAVAILABLE": Problem(
        503,
        "alerts-unavailable",
        "Alert integration unavailable",
        "Production alert persistence is not connected.",
    ),
    "INCIDENT_FORBIDDEN": Problem(
        403,
        "incident-forbidden",
        "Incident access forbidden",
        "This identity may not perform this operation.",
    ),
    "INCIDENT_NOT_FOUND": Problem(
        404,
        "incident-not-found",
        "Incident not found",
        "The incident is not available in this organization.",
    ),
    "ALERT_NOT_FOUND": Problem(
        404, "alert-not-found", "Alert not found", "An alert is not available in this organization."
    ),
    "INCIDENT_ASSIGNEE_INVALID": Problem(
        422,
        "incident-assignee-invalid",
        "Invalid assignee",
        "An active user and membership in this organization are required.",
    ),
    "INCIDENT_INVALID": Problem(
        422,
        "incident-invalid",
        "Invalid incident request",
        "The request does not match the incident contract.",
    ),
    "INCIDENT_TRANSITION_INVALID": Problem(
        409,
        "incident-transition-invalid",
        "Invalid transition",
        "This lifecycle transition is not allowed.",
    ),
    "INCIDENT_VERSION_CONFLICT": Problem(
        409,
        "incident-version-conflict",
        "Incident version conflict",
        "Reload the incident before submitting this change.",
    ),
    "INCIDENT_ALERT_ALREADY_LINKED": Problem(
        409,
        "incident-alert-linked",
        "Alert already linked",
        "This alert is already associated with the incident.",
    ),
    "INCIDENT_UNAVAILABLE": Problem(
        503,
        "incident-unavailable",
        "Incident storage unavailable",
        "The incident operation could not be confirmed.",
    ),
    "MALFORMED_JSON": Problem(
        400, "malformed-json", "Malformed JSON", "Expected valid UTF-8 JSON."
    ),
    "SOURCE_CREDENTIAL_INVALID": Problem(
        401,
        "source-credential-invalid",
        "Source credential invalid",
        "A valid source credential is required.",
    ),
    "SOURCE_INGESTION_FORBIDDEN": Problem(
        403,
        "source-ingestion-forbidden",
        "Source ingestion forbidden",
        "This source credential may not ingest events.",
    ),
    "IDEMPOTENCY_KEY_REUSED": Problem(
        409,
        "idempotency-key-reused",
        "Idempotency key reused",
        "This idempotency key was used with different content.",
    ),
    "EVENT_ID_CONFLICT": Problem(
        409,
        "event-id-conflict",
        "Event identity conflict",
        "An existing external event ID has different content.",
    ),
    "REQUEST_TOO_LARGE": Problem(
        413,
        "request-too-large",
        "Request too large",
        "The request exceeds an ingestion size or count limit.",
    ),
    "UNSUPPORTED_MEDIA_TYPE": Problem(
        415,
        "unsupported-media-type",
        "Unsupported media type",
        "Content-Type must be application/json.",
    ),
    "EVENT_BATCH_INVALID": Problem(
        422,
        "validation-error",
        "Request validation failed",
        "One or more events do not match the v1 event contract.",
    ),
    "RATE_LIMITED": Problem(
        429, "rate-limited", "Source rate limited", "The source rate limit has been exceeded."
    ),
    "INGESTION_UNAVAILABLE": Problem(
        503,
        "ingestion-unavailable",
        "Ingestion unavailable",
        "Durable acceptance could not be confirmed. Retry with the same idempotency key.",
    ),
    "INTERNAL_ERROR": Problem(
        500, "internal-error", "Internal server error", "The request could not be completed."
    ),
}


def error_response(error: Exception, request_id: str) -> JSONResponse:
    # Never stringify exceptions: driver errors can contain credentials and telemetry.
    code = "INTERNAL_ERROR"
    if isinstance(error, (IngestionError, SourceCredentialError, AdapterError, IncidentError)):
        candidate = error.code
        if candidate == "CREDENTIAL_STORAGE_UNAVAILABLE":
            candidate = "INGESTION_UNAVAILABLE"
        if candidate in PROBLEMS:
            code = candidate
    # A bare code cannot satisfy the contract's mandatory Retry-After header.
    if code == "RATE_LIMITED" and not isinstance(error, UpstreamRateLimited):
        code = "INTERNAL_ERROR"
    problem = PROBLEMS[code]
    content = {
        "type": f"https://sentinel.invalid/problems/{problem.slug}",
        "title": problem.title,
        "status": problem.status,
        "code": code,
        "detail": problem.detail,
        "request_id": request_id,
    }
    if code == "EVENT_BATCH_INVALID" and isinstance(error, IngestionError):
        content["errors"] = [
            {
                **({"index": issue.index} if issue.index is not None else {}),
                "path": issue.path,
                "code": issue.code,
                "message": issue.message,
            }
            for issue in error.issues
        ]
    headers = {}
    if code == "SOURCE_CREDENTIAL_INVALID":
        headers["WWW-Authenticate"] = "Bearer"
    if isinstance(error, UpstreamRateLimited):
        headers["Retry-After"] = str(error.retry_after)
    return JSONResponse(content, status_code=problem.status, headers=headers)
