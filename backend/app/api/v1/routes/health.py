from fastapi import APIRouter

router = APIRouter()


@router.get("/health/live", summary="Liveness check")
def liveness() -> dict[str, str]:
    """Confirm that the API process is running; this does not check database readiness."""
    return {"status": "ok", "service": "sentinel-api"}
