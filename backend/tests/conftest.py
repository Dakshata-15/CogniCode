"""Pytest path and async SQLAlchemy engine lifecycle configuration."""

from collections.abc import AsyncIterator
import sys
from pathlib import Path

import pytest_asyncio

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.database import engine  # noqa: E402


@pytest_asyncio.fixture(scope="session", autouse=True)
async def dispose_db_engine_after_session() -> AsyncIterator[None]:
    """Dispose pooled asyncpg connections cleanly on the session event loop."""
    yield
    await engine.dispose()
