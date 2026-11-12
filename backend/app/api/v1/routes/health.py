from fastapi import APIRouter
from sqlalchemy import text
from starlette.responses import JSONResponse

from app.db.session import SessionLocal

router = APIRouter()


@router.get("/health/live", summary="Liveness check")
def liveness() -> dict[str, str]:
    """Confirm that the API process is running; this does not check database readiness."""
    return {"status": "ok", "service": "sentinel-api"}


@router.get("/health/ready", summary="Database readiness check")
def readiness() -> JSONResponse:
    try:
        with SessionLocal() as session:
            session.execute(text("SELECT 1")).scalar_one()
        return JSONResponse({"status": "ready", "database": True})
    except Exception:
        return JSONResponse({"status": "unavailable", "database": False}, status_code=503)
