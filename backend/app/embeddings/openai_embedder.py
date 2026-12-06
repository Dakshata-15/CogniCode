"""OpenAI embedding client, provider factory, and repository-snapshot embedding orchestration."""

import asyncio
import logging
import uuid

from openai import APIConnectionError, APIStatusError, APITimeoutError, AsyncOpenAI, RateLimitError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.embeddings.base import (
    EmbeddingBatchSummary,
    EmbeddingConfigError,
    EmbeddingGenerationError,
    EmbeddingProvider,
    compute_chunk_content_hash,
    format_chunk_for_embedding,
    redact_secret_text,
)
from app.embeddings.gemini_embedder import GeminiEmbeddingClient
from app.models.repository import CodeChunk, Embedding, RepositoryVersion

logger = logging.getLogger(__name__)


class OpenAIEmbeddingClient:
    """Thin async OpenAI embeddings wrapper with retry, secret redaction, and dimension enforcement."""

    provider_name = "openai"

    def __init__(self, settings: Settings | None = None, client: AsyncOpenAI | None = None) -> None:
        self.settings = settings or get_settings()
        self.model_name = self.settings.openai_embedding_model.strip() or "text-embedding-3-small"
        if client is not None:
            self._client = client
        else:
            if not self.settings.openai_configured:
                raise EmbeddingConfigError(
                    "OPENAI_API_KEY is not configured. Set a valid key in backend/.env to enable vector embeddings."
                )
            self._client = AsyncOpenAI(api_key=self.settings.openai_api_key.strip())

    async def embed_query(self, query: str, max_retries: int = 3) -> list[float]:
        """Embed a single retrieval search query."""
        vectors = await self.embed_texts([query], max_retries=max_retries)
        return vectors[0]

    async def embed_texts(
        self,
        texts: list[str],
        max_retries: int = 3,
    ) -> list[list[float]]:
        """Embed a batch of strings with exponential backoff and dimension validation."""
        if not texts:
            return []

        last_exc: Exception | None = None
        for attempt in range(max_retries + 1):
            try:
                kwargs = {
                    "model": self.model_name,
                    "input": texts,
                }
                if self.model_name.startswith("text-embedding-3"):
                    kwargs["dimensions"] = self.settings.embedding_dimensions
                resp = await self._client.embeddings.create(**kwargs)
                vectors = [list(item.embedding) for item in sorted(resp.data, key=lambda d: d.index)]
                if len(vectors) != len(texts):
                    raise EmbeddingGenerationError(
                        f"Expected {len(texts)} embeddings, received {len(vectors)}."
                    )
                expected_dim = self.settings.embedding_dimensions
                for idx, vec in enumerate(vectors):
                    if len(vec) != expected_dim:
                        raise EmbeddingGenerationError(
                            f"Embedding dimension mismatch at index {idx}: expected {expected_dim}, got {len(vec)}."
                        )
                return vectors
            except (RateLimitError, APITimeoutError, APIConnectionError) as exc:
                last_exc = exc
            except APIStatusError as exc:
                detail = redact_secret_text(str(exc), self.settings.openai_api_key)
                if exc.status_code in {401, 403}:
                    raise EmbeddingConfigError(
                        f"OpenAI embeddings authentication error (HTTP {exc.status_code}): {detail[:200]}"
                    ) from exc
                if exc.status_code < 500 and exc.status_code != 429:
                    raise EmbeddingGenerationError(
                        f"OpenAI embeddings API error (HTTP {exc.status_code})."
                    ) from exc
                last_exc = exc

            if attempt < max_retries:
                await asyncio.sleep(min(8.0, 0.75 * (2**attempt)))

        raise EmbeddingGenerationError(
            f"OpenAI embeddings request failed after {max_retries + 1} attempts ({type(last_exc).__name__})."
        ) from last_exc


def get_embedding_client(settings: Settings | None = None) -> EmbeddingProvider:
    """Instantiate the configured embedding provider client (OpenAI or Google Gemini)."""
    cfg = settings or get_settings()
    provider = cfg.resolved_embedding_provider
    if provider == "gemini":
        return GeminiEmbeddingClient(settings=cfg)
    if provider == "openai":
        return OpenAIEmbeddingClient(settings=cfg)
    raise EmbeddingConfigError(
        f"Unsupported EMBEDDING_PROVIDER '{cfg.embedding_provider}'. Expected 'auto', 'openai', or 'gemini'."
    )


async def generate_embeddings_for_version(
    version_id: uuid.UUID,
    db: AsyncSession,
    settings: Settings | None = None,
    embedder: EmbeddingProvider | None = None,
    batch_size: int = 16,
    commit: bool = True,
) -> EmbeddingBatchSummary:
    """Generate and persist pgvector embeddings for chunks lacking an embedding, reusing unchanged hashes."""
    cfg = settings or get_settings()
    client = embedder or get_embedding_client(cfg)
    model_name = getattr(client, "model_name", None) or cfg.resolved_embedding_model

    chunks = list(
        (
            await db.scalars(
                select(CodeChunk)
                .where(CodeChunk.version_id == version_id)
                .order_by(CodeChunk.file_path.asc(), CodeChunk.chunk_index.asc())
            )
        ).all()
    )
    if not chunks:
        return EmbeddingBatchSummary(
            total_chunks=0,
            reused_from_cache=0,
            newly_embedded=0,
            model_name=model_name,
        )

    existing_chunk_ids = set(
        (
            await db.scalars(
                select(Embedding.chunk_id).where(Embedding.version_id == version_id)
            )
        ).all()
    )

    missing_chunks: list[CodeChunk] = []
    for ch in chunks:
        if ch.content_hash is None:
            ch.content_hash = compute_chunk_content_hash(ch.file_path, ch.symbol_name, ch.content)
        if ch.id not in existing_chunk_ids:
            missing_chunks.append(ch)

    await db.flush()

    if not missing_chunks:
        return EmbeddingBatchSummary(
            total_chunks=len(chunks),
            reused_from_cache=len(chunks),
            newly_embedded=0,
            model_name=model_name,
        )

    # Reuse embeddings from prior snapshots of the same repository sharing content_hash + model_name
    needed_hashes = {ch.content_hash for ch in missing_chunks if ch.content_hash}
    cached_vectors_by_hash: dict[str, list[float]] = {}
    if needed_hashes:
        cur_repo_id = await db.scalar(
            select(RepositoryVersion.repository_id).where(RepositoryVersion.id == version_id)
        )
        cache_stmt = (
            select(CodeChunk.content_hash, Embedding.embedding)
            .join(Embedding, Embedding.chunk_id == CodeChunk.id)
            .join(RepositoryVersion, RepositoryVersion.id == CodeChunk.version_id)
            .where(
                CodeChunk.content_hash.in_(needed_hashes),
                Embedding.model_name == model_name,
            )
        )
        if cur_repo_id is not None:
            cache_stmt = cache_stmt.where(RepositoryVersion.repository_id == cur_repo_id)
        rows = (await db.execute(cache_stmt)).all()
        for ch_hash, vec in rows:
            if ch_hash and ch_hash not in cached_vectors_by_hash:
                cached_vectors_by_hash[ch_hash] = list(vec)

    reused_count = 0
    to_embed: list[CodeChunk] = []
    for ch in missing_chunks:
        cached = cached_vectors_by_hash.get(ch.content_hash or "")
        if cached is not None and len(cached) == cfg.embedding_dimensions:
            db.add(
                Embedding(
                    chunk_id=ch.id,
                    version_id=version_id,
                    model_name=model_name,
                    embedding=cached,
                )
            )
            reused_count += 1
        else:
            to_embed.append(ch)

    if commit and reused_count > 0:
        await db.commit()

    newly_embedded = 0
    for start in range(0, len(to_embed), batch_size):
        batch = to_embed[start : start + batch_size]
        texts = [format_chunk_for_embedding(ch) for ch in batch]
        vectors = await client.embed_texts(texts)
        for ch, vec in zip(batch, vectors):
            db.add(
                Embedding(
                    chunk_id=ch.id,
                    version_id=version_id,
                    model_name=model_name,
                    embedding=vec,
                )
            )
            newly_embedded += 1
        if commit:
            await db.commit()

    if not commit:
        await db.flush()
    return EmbeddingBatchSummary(
        total_chunks=len(chunks),
        reused_from_cache=reused_count + len(existing_chunk_ids),
        newly_embedded=newly_embedded,
        model_name=model_name,
    )
