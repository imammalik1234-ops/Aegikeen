from fastapi import APIRouter

from app.api.v1.routes.health import router as health_router
from app.api.v1.routes.incidents import router as incident_router
from app.api.v1.routes.ingestion import router as ingestion_router

api_router = APIRouter()
api_router.include_router(health_router, tags=["health"])
api_router.include_router(ingestion_router, tags=["ingestion"])
api_router.include_router(incident_router)
