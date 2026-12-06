"""Application configuration loaded from environment variables."""

from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


_BACKEND_DIR = Path(__file__).resolve().parents[2]
_PLACEHOLDER_PREFIXES = (
    "your_",
    "your-",
    "changeme",
    "placeholder",
    "sk-example",
    "paste_",
    "paste-",
    "replace_",
    "<",
)


def _is_real_secret(value: str | None) -> bool:
    if not value:
        return False
    lowered = value.strip().lower()
    if not lowered:
        return False
    return not any(lowered.startswith(prefix) for prefix in _PLACEHOLDER_PREFIXES)


class Settings(BaseSettings):
    """Typed runtime settings for the CogniCode FastAPI backend."""

    model_config = SettingsConfigDict(
        env_file=str(_BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "CogniCode"
    app_env: str = "development"
    log_level: str = "INFO"
    cors_origins: List[str] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"]
    )

    # PostgreSQL + pgvector
    database_url: str = (
        "postgresql+asyncpg://cognicode:cognicode_dev_password@localhost:5433/cognicode"
    )
    database_sync_url: str = (
        "postgresql+psycopg://cognicode:cognicode_dev_password@localhost:5433/cognicode"
    )

    # Ingestion Limits & Security
    repo_storage_dir: Path = _BACKEND_DIR / "data" / "repos"
    max_file_size_bytes: int = 524_288  # 512 KB
    max_repo_size_mb: int = 100
    clone_timeout_seconds: int = 120
    github_api_timeout_seconds: int = 15
    allowed_github_hosts: List[str] = Field(default_factory=lambda: ["github.com"])

    # AI / Retrieval
    llm_provider: str = "openai"
    embedding_provider: str = "auto"  # "auto" | "openai" | "gemini"
    openai_api_key: str = ""
    openai_base_url: str | None = None
    openai_embedding_model: str = "text-embedding-3-small"
    openai_chat_model: str = "gpt-4o-mini"
    gemini_api_key: str = ""
    gemini_embedding_model: str = "gemini-embedding-001"
    gemini_embedding_base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    embedding_dimensions: int = 1536
    enable_reranker: bool = False

    # GitHub & Webhooks
    github_token: str = ""
    github_webhook_secret: str = ""

    # GitHub MCP Integration (Phase 7)
    # Modes: "builtin" (in-process official MCPServer), "stdio" (external stdio MCP server), "remote_http" (Streamable HTTP MCP)
    github_mcp_mode: str = "builtin"
    github_mcp_url: str = ""
    github_mcp_command: str = ""
    github_mcp_args: List[str] = Field(default_factory=list)
    github_mcp_timeout_seconds: int = 20

    @property
    def openai_configured(self) -> bool:
        return _is_real_secret(self.openai_api_key)

    @property
    def resolved_embedding_provider(self) -> str:
        mode = self.embedding_provider.strip().lower()
        if mode in {"openai", "gemini"}:
            return mode
        if mode != "auto":
            return mode
        if _is_real_secret(self.gemini_api_key):
            return "gemini"
        base = (self.openai_base_url or "").strip().lower()
        if "generativelanguage.googleapis.com" in base:
            return "gemini"
        if self.openai_api_key.strip().startswith("AIza"):
            return "gemini"
        return "openai"

    @property
    def resolved_embedding_model(self) -> str:
        if self.resolved_embedding_provider == "gemini":
            raw = self.gemini_embedding_model.strip()
            return raw.removeprefix("models/") or "gemini-embedding-001"
        return self.openai_embedding_model.strip()

    @property
    def embedding_configured(self) -> bool:
        provider = self.resolved_embedding_provider
        if provider == "gemini":
            return _is_real_secret(self.gemini_api_key) or _is_real_secret(self.openai_api_key)
        if provider == "openai":
            return _is_real_secret(self.openai_api_key)
        return False

    @property
    def github_token_configured(self) -> bool:
        return _is_real_secret(self.github_token)

    @property
    def webhook_secret_configured(self) -> bool:
        return _is_real_secret(self.github_webhook_secret)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
