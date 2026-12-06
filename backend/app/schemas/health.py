"""Health and non-secret runtime settings schemas."""

from pydantic import BaseModel


class HealthResponse(BaseModel):
    status: str  # "ok" or "degraded"
    app_name: str
    environment: str
    database_connected: bool
    pgvector_enabled: bool
    database_error: str | None = None
    phase: str = "Phase 1 - Foundation"


class PublicSettingsResponse(BaseModel):
    app_name: str
    environment: str
    max_file_size_bytes: int
    max_repo_size_mb: int
    allowed_github_hosts: list[str]
    llm_provider: str
    embedding_provider: str = "openai"
    embedding_model: str = "text-embedding-3-small"
    openai_embedding_model: str
    openai_chat_model: str
    embedding_dimensions: int
    enable_reranker: bool
    openai_configured: bool
    embedding_configured: bool = False
    llm_configured: bool
    github_token_configured: bool
    webhook_secret_configured: bool
    github_mcp_mode: str = "builtin"
