"""Versioned API router aggregation."""

from fastapi import APIRouter

from app.api.explorer import router as explorer_router
from app.api.health import router as health_router
from app.api.repositories import router as repositories_router
from app.api.settings import router as settings_router

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health_router)
api_router.include_router(settings_router)
api_router.include_router(repositories_router)
api_router.include_router(explorer_router)
