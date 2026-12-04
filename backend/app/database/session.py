"""Async SQLAlchemy engine, session factory, and database health verification."""

import logging
from collections.abc import AsyncGenerator
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

engine = create_async_engine(
    settings.database_url,
    echo=False,
    pool_pre_ping=True,
)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """Yield an async database session for FastAPI endpoints."""
    async with AsyncSessionLocal() as session:
        yield session


@dataclass(slots=True)
class DatabaseHealth:
    """Structured database and pgvector readiness status."""

    connected: bool
    pgvector_enabled: bool
    error: str | None = None


async def check_database_health() -> DatabaseHealth:
    """Verify PostgreSQL connectivity and pgvector extension presence."""
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
            result = await conn.execute(
                text("SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector')")
            )
            pgvector_enabled = bool(result.scalar())
            return DatabaseHealth(connected=True, pgvector_enabled=pgvector_enabled)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Database health check failed: %s", type(exc).__name__)
        return DatabaseHealth(
            connected=False,
            pgvector_enabled=False,
            error="PostgreSQL connection unavailable. Start Docker pgvector or check DATABASE_URL.",
        )
