from fastapi import FastAPI

from app.api.middleware import RequestBoundary
from app.api.v1.router import api_router
from app.core.config import settings


def create_app() -> FastAPI:
    application = FastAPI(
        title=f"{settings.app_name} API",
        version="0.1.0",
        description="Security monitoring and incident investigation platform.",
    )
    application.include_router(api_router, prefix="/api/v1")
    application.add_middleware(RequestBoundary)
    return application


app = create_app()
