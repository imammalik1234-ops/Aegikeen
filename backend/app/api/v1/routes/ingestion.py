"""A bounded HTTP adapter; validation and transactions belong to IngestionService."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from app.api.dependencies import authenticate_source, get_ingestion_limits, get_ingestion_service
from app.api.errors import AdapterError
from app.api.schemas import EVENT_REQUEST_SCHEMA, BatchResponse, ProblemResponse
from app.modules.ingestion.service import IngestionService
from app.modules.ingestion.validation import IngestionLimits
from app.modules.sources.service import VerifiedSourceCredential

router = APIRouter()


async def bounded_body(request: Request, maximum: int) -> bytes:
    # A declared length is only an early rejection hint. Count streamed bytes even
    # if it is absent, malformed, duplicated or smaller than the real body.
    lengths = request.headers.getlist("content-length")
    if len(lengths) == 1:
        length = lengths[0]
        if length.isascii() and length.isdecimal():
            # Compare as decimal text, avoiding unbounded integer parsing.
            length = length.lstrip("0") or "0"
            limit = str(maximum)
            if len(length) > len(limit) or (len(length) == len(limit) and length > limit):
                raise AdapterError("REQUEST_TOO_LARGE")
    body = bytearray()
    async for chunk in request.stream():
        if len(chunk) > maximum - len(body):
            raise AdapterError("REQUEST_TOO_LARGE")
        body.extend(chunk)
    return bytes(body)


@router.post(
    "/events/batch",
    status_code=202,
    response_model=BatchResponse,
    summary="Durably accept a source event batch",
    responses={
        200: {"model": BatchResponse, "description": "All events are exact duplicates"},
        **{
            status: {"model": ProblemResponse}
            for status in (400, 401, 403, 409, 413, 415, 422, 429, 500, 503)
        },
    },
    openapi_extra={
        "parameters": [
            {
                "name": "Idempotency-Key",
                "in": "header",
                "required": True,
                "schema": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 128,
                    "pattern": "^[!-~]+$",
                },
            }
        ],
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": {
                        "type": "object",
                        "required": ["events"],
                        "additionalProperties": False,
                        "properties": {
                            "events": {
                                "type": "array",
                                "minItems": 1,
                                "maxItems": 100,
                                "items": EVENT_REQUEST_SCHEMA,
                            }
                        },
                    }
                }
            },
        },
    },
)
async def ingest_batch(
    request: Request,
    context: Annotated[VerifiedSourceCredential, Depends(authenticate_source)],
    limits: Annotated[IngestionLimits, Depends(get_ingestion_limits)],
    service: Annotated[IngestionService, Depends(get_ingestion_service)],
) -> JSONResponse:
    media_types = request.headers.getlist("content-type")
    if (
        len(media_types) != 1
        or media_types[0].split(";", 1)[0].strip().lower() != "application/json"
    ):
        raise AdapterError("UNSUPPORTED_MEDIA_TYPE")
    body = await bounded_body(request, limits.max_body_bytes)
    keys = request.headers.getlist("idempotency-key")
    # Missing/ambiguous keys use the existing service's validation and error details.
    key = keys[0] if len(keys) == 1 else ""
    result = await run_in_threadpool(service.ingest, context, key, body)
    return JSONResponse(
        result.response,
        status_code=202 if result.response["accepted_count"] else 200,
        headers={"Idempotent-Replay": "true"} if result.replayed else {},
    )
