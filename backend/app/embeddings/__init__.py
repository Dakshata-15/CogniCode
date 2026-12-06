"""Embedding providers, hashing, caching, and pgvector generation helpers."""

from app.embeddings.base import (
    EmbeddingBatchSummary,
    EmbeddingConfigError,
    EmbeddingGenerationError,
    EmbeddingProvider,
    compute_chunk_content_hash,
    format_chunk_for_embedding,
    l2_normalize,
    redact_secret_text,
)
from app.embeddings.gemini_embedder import GeminiEmbeddingClient
from app.embeddings.openai_embedder import (
    OpenAIEmbeddingClient,
    generate_embeddings_for_version,
    get_embedding_client,
)

__all__ = [
    "EmbeddingBatchSummary",
    "EmbeddingConfigError",
    "EmbeddingGenerationError",
    "EmbeddingProvider",
    "GeminiEmbeddingClient",
    "OpenAIEmbeddingClient",
    "compute_chunk_content_hash",
    "format_chunk_for_embedding",
    "generate_embeddings_for_version",
    "get_embedding_client",
    "l2_normalize",
    "redact_secret_text",
]
