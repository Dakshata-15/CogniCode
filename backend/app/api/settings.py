"""Non-secret runtime settings endpoint."""

from fastapi import APIRouter

from app.config import get_settings
from app.schemas.health import PublicSettingsResponse

router = APIRouter(tags=["settings"])


@router.get("/settings", response_model=PublicSettingsResponse)
async def read_public_settings() -> PublicSettingsResponse:
    """Expose sanitized backend configuration without leaking credentials."""
    s = get_settings()
    return PublicSettingsResponse(
        app_name=s.app_name,
        environment=s.app_env,
        max_file_size_bytes=s.max_file_size_bytes,
        max_repo_size_mb=s.max_repo_size_mb,
        allowed_github_hosts=s.allowed_github_hosts,
        llm_provider=s.llm_provider,
        embedding_provider=s.resolved_embedding_provider,
        embedding_model=s.resolved_embedding_model,
        openai_embedding_model=s.openai_embedding_model,
        openai_chat_model=s.openai_chat_model,
        embedding_dimensions=s.embedding_dimensions,
        enable_reranker=s.enable_reranker,
        openai_configured=s.openai_configured,
        embedding_configured=s.embedding_configured,
        llm_configured=s.openai_configured,
        github_token_configured=s.github_token_configured,
        webhook_secret_configured=s.webhook_secret_configured,
        github_mcp_mode=s.github_mcp_mode,
    )
