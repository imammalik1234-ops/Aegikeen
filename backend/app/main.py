from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError

from app.api.errors import AdapterError, error_response
from app.api.middleware import RequestBoundary
from app.api.v1.router import api_router
from app.core.config import settings
from app.core.logging import configure_logging


def create_app() -> FastAPI:
    configure_logging()
    application = FastAPI(
        title=f"{settings.app_name} API",
        version="0.1.0",
        description="Security monitoring and incident investigation platform.",
    )
    application.include_router(api_router, prefix="/api/v1")
    application.add_middleware(RequestBoundary)

    @application.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, error: RequestValidationError):
        # Pydantic's default errors include attacker-controlled input values.
        return error_response(AdapterError("INCIDENT_INVALID"), request.state.request_id)

    return application


app = create_app()
