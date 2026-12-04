"""Reciprocal Rank Fusion (RRF) combining BM25 and pgvector semantic retrieval."""

from dataclasses import dataclass
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.embeddings.openai_embedder import (
    EmbeddingConfigError,
    EmbeddingGenerationError,
    OpenAIEmbeddingClient,
)
from app.retrieval.bm25_retriever import search_bm25
from app.retrieval.types import RetrievedChunk
from app.retrieval.vector_retriever import VectorUnavailableError, search_vector


@dataclass(frozen=True, slots=True)
class HybridSearchOutcome:
    """Combined hybrid retrieval result with capability & fallback diagnostics."""

    results: list[RetrievedChunk]
    vector_used: bool
    bm25_used: bool
    degraded_reason: str | None = None


def fuse_reciprocal_rank(
    bm25_hits: list[RetrievedChunk],
    vector_hits: list[RetrievedChunk],
    top_k: int = 10,
    rrf_k: int = 60,
    bm25_weight: float = 1.0,
    vector_weight: float = 1.0,
) -> list[RetrievedChunk]:
    """Fuse BM25 and vector ranked lists via RRF, removing duplicates by chunk_id."""
    if rrf_k <= 0:
        raise ValueError("rrf_k must be a positive integer.")

    fused_scores: dict[uuid.UUID, float] = {}
    merged: dict[uuid.UUID, RetrievedChunk] = {}

    for rank, hit in enumerate(bm25_hits, start=1):
        cid = hit.chunk_id
        fused_scores[cid] = fused_scores.get(cid, 0.0) + bm25_weight * (1.0 / (rrf_k + rank))
        if cid not in merged:
            merged[cid] = RetrievedChunk(
                chunk_id=hit.chunk_id,
                repository_id=hit.repository_id,
                version_id=hit.version_id,
                file_path=hit.file_path,
                language=hit.language,
                symbol_name=hit.symbol_name,
                chunk_type=hit.chunk_type,
                start_line=hit.start_line,
                end_line=hit.end_line,
                content=hit.content,
                score=0.0,
                retrieval_method="hybrid_rrf",
                bm25_score=hit.bm25_score,
                bm25_rank=rank,
            )

    for rank, hit in enumerate(vector_hits, start=1):
        cid = hit.chunk_id
        fused_scores[cid] = fused_scores.get(cid, 0.0) + vector_weight * (1.0 / (rrf_k + rank))
        if cid not in merged:
            merged[cid] = RetrievedChunk(
                chunk_id=hit.chunk_id,
                repository_id=hit.repository_id,
                version_id=hit.version_id,
                file_path=hit.file_path,
                language=hit.language,
                symbol_name=hit.symbol_name,
                chunk_type=hit.chunk_type,
                start_line=hit.start_line,
                end_line=hit.end_line,
                content=hit.content,
                score=0.0,
                retrieval_method="hybrid_rrf",
                vector_score=hit.vector_score,
                vector_rank=rank,
            )
        else:
            merged[cid].vector_score = hit.vector_score
            merged[cid].vector_rank = rank

    ordered = sorted(
        merged.values(),
        key=lambda item: (
            -fused_scores[item.chunk_id],
            -(item.bm25_score or 0.0),
            -(item.vector_score or 0.0),
            item.file_path,
            item.start_line,
        ),
    )

    for item in ordered:
        rrf = round(fused_scores[item.chunk_id], 6)
        item.score = rrf
        item.rrf_score = rrf

    return ordered[:top_k]


async def search_hybrid_rrf(
    repository_id: uuid.UUID,
    version_id: uuid.UUID,
    query: str,
    db: AsyncSession,
    top_k: int = 10,
    candidate_k: int = 20,
    rrf_k: int = 60,
    bm25_weight: float = 1.0,
    vector_weight: float = 1.0,
    settings: Settings | None = None,
    embedder: OpenAIEmbeddingClient | None = None,
    allow_bm25_fallback: bool = True,
) -> HybridSearchOutcome:
    """Run independent BM25 + pgvector searches and combine them via Reciprocal Rank Fusion."""
    cfg = settings or get_settings()
    fetch_k = max(top_k, candidate_k)

    bm25_hits = await search_bm25(
        repository_id=repository_id,
        version_id=version_id,
        query=query,
        db=db,
        top_k=fetch_k,
    )

    vector_hits: list[RetrievedChunk] = []
    vector_used = False
    degraded_reason: str | None = None

    try:
        vector_hits = await search_vector(
            repository_id=repository_id,
            version_id=version_id,
            query=query,
            db=db,
            top_k=fetch_k,
            settings=cfg,
            embedder=embedder,
        )
        vector_used = True
    except (VectorUnavailableError, EmbeddingConfigError, EmbeddingGenerationError) as exc:
        if not allow_bm25_fallback:
            raise
        degraded_reason = str(exc)

    fused = fuse_reciprocal_rank(
        bm25_hits=bm25_hits,
        vector_hits=vector_hits,
        top_k=top_k,
        rrf_k=rrf_k,
        bm25_weight=bm25_weight,
        vector_weight=vector_weight,
    )

    if not vector_used:
        for item in fused:
            item.retrieval_method = "bm25_fallback"

    return HybridSearchOutcome(
        results=fused,
        vector_used=vector_used,
        bm25_used=True,
        degraded_reason=degraded_reason,
    )
