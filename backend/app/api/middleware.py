"""Request correlation and a non-disclosing boundary around HTTP application code."""

import json
import logging
import time
from uuid import uuid4

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.errors import error_response

logger = logging.getLogger("sentinel.http")


class RequestBoundary:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = str(uuid4())
        scope.setdefault("state", {})["request_id"] = request_id
        started = False
        status = 500
        start = time.perf_counter()

        async def send_with_id(message: Message) -> None:
            nonlocal started, status
            if message["type"] == "http.response.start":
                started = True
                status = message["status"]
                headers = [
                    (key, value)
                    for key, value in message.get("headers", [])
                    if key.lower() != b"x-request-id"
                ]
                message = {
                    **message,
                    "headers": [*headers, (b"x-request-id", request_id.encode("ascii"))],
                }
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        except Exception as error:
            if started:
                # Cannot replace an already-started response. Suppress the original
                # exception chain so server diagnostics cannot expose its contents.
                raise RuntimeError("HTTP response delivery failed") from None
            response = error_response(error, request_id)
            # Handle here rather than rethrowing to server error logging, which can
            # print sensitive exception messages even with a sanitized HTTP handler.
            await response(scope, receive, send_with_id)
        finally:
            logger.info(
                "%s",
                json.dumps(
                    {
                        "request_id": request_id,
                        "status": status,
                        "duration_ms": int((time.perf_counter() - start) * 1000),
                    }
                ),
            )
