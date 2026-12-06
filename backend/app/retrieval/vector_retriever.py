"""PostgreSQL pgvector cosine similarity semantic retriever."""

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.embeddings.base import EmbeddingProvider
from app.embeddings.openai_embedder import get_embedding_client
from app.models.repository import CodeChunk, Embedding
from app.retrieval.types import RetrievedChunk


class VectorUnavailableError(RuntimeError):
    """Raised when semantic search cannot run due to missing embeddings or API key."""


async def count_version_embeddings(version_id: uuid.UUID, db: AsyncSession) -> int:
    """Return number of stored pgvector embeddings for a repository snapshot."""
    count = await db.scalar(
        select(func.count(Embedding.id)).where(Embedding.version_id == version_id)
    )
    return int(count or 0)


async def search_vector_by_embedding(
    repository_id: uuid.UUID,
    version_id: uuid.UUID,
    query_vector: list[float],
    db: AsyncSession,
    top_k: int = 10,
) -> list[RetrievedChunk]:
    """Query pgvector cosine similarity strictly filtered by version_id."""
    distance_expr = Embedding.embedding.cosine_distance(query_vector)
    stmt = (
        select(CodeChunk, (1.0 - distance_expr).label("similarity"))
        .join(Embedding, Embedding.chunk_id == CodeChunk.id)
        .where(
            Embedding.version_id == version_id,
            CodeChunk.version_id == version_id,
        )
        .order_by(distance_expr.asc())
        .limit(top_k)
    )
    rows = (await db.execute(stmt)).all()
    results: list[RetrievedChunk] = []
    for rank, (chunk, sim) in enumerate(rows, start=1):
        similarity = float(sim) if sim is not None else 0.0
        results.append(
            RetrievedChunk(
                chunk_id=chunk.id,
                repository_id=repository_id,
                version_id=version_id,
                file_path=chunk.file_path,
                language=chunk.language,
                symbol_name=chunk.symbol_name,
                chunk_type=chunk.chunk_type,
                start_line=chunk.start_line,
                end_line=chunk.end_line,
                content=chunk.content,
                score=round(similarity, 6),
                retrieval_method="vector",
                vector_score=round(similarity, 6),
                vector_rank=rank,
            )
        )
    return results


async def search_vector(
    repository_id: uuid.UUID,
    version_id: uuid.UUID,
    query: str,
    db: AsyncSession,
    top_k: int = 10,
    settings: Settings | None = None,
    embedder: EmbeddingProvider | None = None,
) -> list[RetrievedChunk]:
    """Embed query with the configured embedding provider and run pgvector cosine search."""
    cfg = settings or get_settings()
    embedded_count = await count_version_embeddings(version_id, db)
    if embedded_count == 0:
        raise VectorUnavailableError(
            "No vector embeddings exist for this repository snapshot yet. Generate embeddings first."
        )

    client = embedder or get_embedding_client(cfg)
    if hasattr(client, "embed_query"):
        query_vec = await client.embed_query(query)
    else:
        query_vec = (await client.embed_texts([query]))[0]
    return await search_vector_by_embedding(
        repository_id=repository_id,
        version_id=version_id,
        query_vector=query_vec,
        db=db,
        top_k=top_k,
    )
