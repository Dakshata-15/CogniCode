"""Health check endpoint."""

from fastapi import APIRouter

from app.config import get_settings
from app.database import check_database_health
from app.schemas.health import HealthResponse

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
async def get_health() -> HealthResponse:
    """Return service, database connectivity, and pgvector readiness status."""
    settings = get_settings()
    db_health = await check_database_health()
    overall = "ok" if (db_health.connected and db_health.pgvector_enabled) else "degraded"
    return HealthResponse(
        status=overall,
        app_name=settings.app_name,
        environment=settings.app_env,
        database_connected=db_health.connected,
        pgvector_enabled=db_health.pgvector_enabled,
        database_error=db_health.error,
    )
