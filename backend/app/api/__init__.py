"""Versioned API router aggregation."""

from fastapi import APIRouter

from app.api.architecture import router as architecture_router
from app.api.benchmarks import router as benchmarks_router
from app.api.chat import router as chat_router
from app.api.contributions import router as contributions_router
from app.api.explorer import router as explorer_router
from app.api.health import router as health_router
from app.api.repositories import router as repositories_router
from app.api.retrieval import router as retrieval_router
from app.api.settings import router as settings_router
from app.api.sync import router as sync_router

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health_router)
api_router.include_router(settings_router)
api_router.include_router(repositories_router)
api_router.include_router(explorer_router)
api_router.include_router(retrieval_router)
api_router.include_router(benchmarks_router)
api_router.include_router(chat_router)
api_router.include_router(architecture_router)
api_router.include_router(sync_router)
api_router.include_router(contributions_router)
