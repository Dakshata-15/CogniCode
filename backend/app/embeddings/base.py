"""Shared embedding provider interface, exceptions, hashing, and secret redaction utilities."""

from dataclasses import dataclass
import hashlib
import math
import re
from typing import Protocol

from app.models.repository import CodeChunk

_SECRET_REDACT_RE = re.compile(
    r"(AIza[0-9A-Za-z_-]{10,}|sk-[0-9A-Za-z_-]{10,}|ghp_[0-9A-Za-z]{10,}|github_pat_[0-9A-Za-z_]{10,}|Bearer\s+\S+)",
    re.IGNORECASE,
)


class EmbeddingConfigError(RuntimeError):
    """Raised when embedding provider configuration is missing or invalid."""


class EmbeddingGenerationError(RuntimeError):
    """Raised when embedding generation fails after retries or returns invalid output."""


@dataclass(frozen=True, slots=True)
class EmbeddingBatchSummary:
    total_chunks: int
    reused_from_cache: int
    newly_embedded: int
    model_name: str


class EmbeddingProvider(Protocol):
    """Protocol implemented by OpenAI and Google Gemini embedding clients."""

    provider_name: str
    model_name: str

    async def embed_texts(self, texts: list[str], max_retries: int = 3) -> list[list[float]]: ...

    async def embed_query(self, query: str, max_retries: int = 3) -> list[float]: ...


def redact_secret_text(text: str, raw_key: str = "") -> str:
    """Strip explicit API keys and known token formats before logging or raising."""
    cleaned = text
    stripped = raw_key.strip()
    if stripped:
        cleaned = cleaned.replace(stripped, "[REDACTED]")
    return _SECRET_REDACT_RE.sub("[REDACTED]", cleaned)


def l2_normalize(vector: list[float]) -> list[float]:
    """Return a unit-L2-normalized copy of a vector (preserves cosine alignment for truncated Matryoshka dims)."""
    norm = math.sqrt(sum(v * v for v in vector))
    if norm <= 0.0:
        return list(vector)
    return [v / norm for v in vector]


def compute_chunk_content_hash(
    file_path: str,
    symbol_name: str | None,
    content: str,
) -> str:
    """Compute a deterministic SHA-256 digest for deduplicating unchanged chunk embeddings."""
    payload = f"{file_path}\n{symbol_name or ''}\n{content}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def format_chunk_for_embedding(chunk: CodeChunk) -> str:
    """Format chunk metadata + source code into an embedding-ready document."""
    header = (
        f"File: {chunk.file_path}\n"
        f"Language: {chunk.language}\n"
        f"Symbol: {chunk.symbol_name or 'module'}\n"
        f"Type: {chunk.chunk_type}\n"
        f"Lines: {chunk.start_line}-{chunk.end_line}\n"
    )
    return f"{header}\n{chunk.content}"
