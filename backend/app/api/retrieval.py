"""Retrieval API endpoints: BM25 keyword search, pgvector semantic search, Hybrid RRF, and embedding generation."""

import time
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.explorer import _get_active_version
from app.config import get_settings
from app.database import get_db
from app.embeddings.openai_embedder import (
    EmbeddingConfigError,
    EmbeddingGenerationError,
    generate_embeddings_for_version,
)
from app.models.repository import Repository, RepositoryVersion
from app.retrieval.bm25_retriever import search_bm25
from app.retrieval.hybrid_rrf import search_hybrid_rrf
from app.retrieval.types import RetrievedChunk
from app.retrieval.vector_retriever import VectorUnavailableError, search_vector
from app.schemas.retrieval import (
    GenerateEmbeddingsResponse,
    RetrievalSearchRequest,
    RetrievalSearchResponse,
    RetrievedChunkSchema,
)

router = APIRouter(prefix="/repositories", tags=["retrieval"])


async def _resolve_target_version(
    repo_id: uuid.UUID,
    requested_version_id: uuid.UUID | None,
    db: AsyncSession,
) -> RepositoryVersion:
    if requested_version_id is None:
        return await _get_active_version(repo_id, db)

    repo = await db.scalar(select(Repository).where(Repository.id == repo_id))
    if repo is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Repository not found.")

    version = await db.scalar(
        select(RepositoryVersion).where(
            RepositoryVersion.id == requested_version_id,
            RepositoryVersion.repository_id == repo_id,
        )
    )
    if version is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Requested repository version not found for this repository.",
        )
    return version


def _to_schema(hit: RetrievedChunk) -> RetrievedChunkSchema:
    return RetrievedChunkSchema(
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
        score=hit.score,
        retrieval_method=hit.retrieval_method,
        bm25_score=hit.bm25_score,
        bm25_rank=hit.bm25_rank,
        vector_score=hit.vector_score,
        vector_rank=hit.vector_rank,
        rrf_score=hit.rrf_score,
    )


@router.post("/{repo_id}/search/bm25", response_model=RetrievalSearchResponse)
async def bm25_code_search(
    repo_id: uuid.UUID,
    payload: RetrievalSearchRequest,
    db: AsyncSession = Depends(get_db),
) -> RetrievalSearchResponse:
    """Execute BM25 keyword retrieval over AST-indexed code chunks."""
    version = await _resolve_target_version(repo_id, payload.version_id, db)
    t0 = time.perf_counter()
    hits = await search_bm25(
        repository_id=repo_id,
        version_id=version.id,
        query=payload.query,
        db=db,
        top_k=payload.top_k,
    )
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return RetrievalSearchResponse(
        repository_id=repo_id,
        version_id=version.id,
        query=payload.query,
        mode="bm25",
        total=len(hits),
        latency_ms=elapsed_ms,
        vector_used=False,
        bm25_used=True,
        results=[_to_schema(h) for h in hits],
    )


@router.post("/{repo_id}/search/vector", response_model=RetrievalSearchResponse)
async def vector_code_search(
    repo_id: uuid.UUID,
    payload: RetrievalSearchRequest,
    db: AsyncSession = Depends(get_db),
) -> RetrievalSearchResponse:
    """Execute semantic pgvector cosine similarity retrieval."""
    version = await _resolve_target_version(repo_id, payload.version_id, db)
    settings = get_settings()
    t0 = time.perf_counter()
    try:
        hits = await search_vector(
            repository_id=repo_id,
            version_id=version.id,
            query=payload.query,
            db=db,
            top_k=payload.top_k,
            settings=settings,
        )
    except (VectorUnavailableError, EmbeddingConfigError, EmbeddingGenerationError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return RetrievalSearchResponse(
        repository_id=repo_id,
        version_id=version.id,
        query=payload.query,
        mode="vector",
        total=len(hits),
        latency_ms=elapsed_ms,
        vector_used=True,
        bm25_used=False,
        results=[_to_schema(h) for h in hits],
    )


@router.post("/{repo_id}/search/hybrid", response_model=RetrievalSearchResponse)
async def hybrid_code_search(
    repo_id: uuid.UUID,
    payload: RetrievalSearchRequest,
    db: AsyncSession = Depends(get_db),
) -> RetrievalSearchResponse:
    """Execute Hybrid BM25 + pgvector cosine retrieval combined via Reciprocal Rank Fusion."""
    version = await _resolve_target_version(repo_id, payload.version_id, db)
    settings = get_settings()
    t0 = time.perf_counter()
    try:
        outcome = await search_hybrid_rrf(
            repository_id=repo_id,
            version_id=version.id,
            query=payload.query,
            db=db,
            top_k=payload.top_k,
            candidate_k=payload.candidate_k,
            rrf_k=payload.rrf_k,
            bm25_weight=payload.bm25_weight,
            vector_weight=payload.vector_weight,
            settings=settings,
            allow_bm25_fallback=payload.allow_bm25_fallback,
        )
    except (VectorUnavailableError, EmbeddingConfigError, EmbeddingGenerationError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return RetrievalSearchResponse(
        repository_id=repo_id,
        version_id=version.id,
        query=payload.query,
        mode="hybrid_rrf" if outcome.vector_used else "bm25_fallback",
        total=len(outcome.results),
        latency_ms=elapsed_ms,
        vector_used=outcome.vector_used,
        bm25_used=outcome.bm25_used,
        degraded_reason=outcome.degraded_reason,
        results=[_to_schema(h) for h in outcome.results],
    )


@router.post("/{repo_id}/embeddings/generate", response_model=GenerateEmbeddingsResponse)
async def generate_repository_embeddings(
    repo_id: uuid.UUID,
    version_id: uuid.UUID | None = None,
    db: AsyncSession = Depends(get_db),
) -> GenerateEmbeddingsResponse:
    """Generate and persist pgvector embeddings for all un-embedded chunks in a snapshot."""
    version = await _resolve_target_version(repo_id, version_id, db)
    settings = get_settings()
    try:
        summary = await generate_embeddings_for_version(
            version_id=version.id,
            db=db,
            settings=settings,
        )
    except (EmbeddingConfigError, EmbeddingGenerationError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    return GenerateEmbeddingsResponse(
        repository_id=repo_id,
        version_id=version.id,
        total_chunks=summary.total_chunks,
        reused_from_cache=summary.reused_from_cache,
        newly_embedded=summary.newly_embedded,
        model_name=summary.model_name,
    )
