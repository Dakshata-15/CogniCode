"""CogniCode FastAPI application entrypoint."""

import logging

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from app.api import api_router
from app.config import get_settings

settings = get_settings()

logging.basicConfig(
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
security_logger = logging.getLogger("cognicode.security")

has_wildcard_origin = "*" in settings.cors_origins
if getattr(settings, "app_env", "development").lower() == "production" and has_wildcard_origin:
    security_logger.warning(
        "Wildcard CORS origin '*' configured in production; disabling allow_credentials."
    )

app = FastAPI(
    title=settings.app_name,
    description="AI-Powered Repository Intelligence and Developer Onboarding Platform",
    version="0.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=not has_wildcard_origin,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next) -> Response:
    """Attach baseline defensive HTTP security headers to all API responses."""
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault(
        "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
    )
    return response


app.include_router(api_router)


@app.get("/", tags=["root"])
async def root() -> dict[str, str]:
    """Basic root endpoint redirecting developers to API docs."""
    return {
        "name": settings.app_name,
        "tagline": "Understand Code. Connect Logic. Navigate Complexity.",
        "docs": "/docs",
        "health": "/api/v1/health",
    }
