from fastapi import FastAPI

from app.api.v1.router import api_router
from app.core.config import settings

app = FastAPI(
    title=f"{settings.app_name} API",
    version="0.1.0",
    description="Security monitoring and incident investigation platform.",
)
app.include_router(api_router, prefix="/api/v1")
