"""Pydantic schemas for keyword, semantic, hybrid retrieval, and embedding generation."""

import uuid

from pydantic import BaseModel, Field


class RetrievalSearchRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=1000)
    version_id: uuid.UUID | None = None
    top_k: int = Field(default=10, ge=1, le=50)
    candidate_k: int = Field(default=20, ge=5, le=100)
    rrf_k: int = Field(default=60, ge=1, le=200)
    bm25_weight: float = Field(default=1.0, ge=0.0, le=5.0)
    vector_weight: float = Field(default=1.0, ge=0.0, le=5.0)
    allow_bm25_fallback: bool = True


class RetrievedChunkSchema(BaseModel):
    chunk_id: uuid.UUID
    repository_id: uuid.UUID
    version_id: uuid.UUID
    file_path: str
    language: str
    symbol_name: str | None = None
    chunk_type: str
    start_line: int
    end_line: int
    content: str
    score: float
    retrieval_method: str
    bm25_score: float | None = None
    bm25_rank: int | None = None
    vector_score: float | None = None
    vector_rank: int | None = None
    rrf_score: float | None = None


class RetrievalSearchResponse(BaseModel):
    repository_id: uuid.UUID
    version_id: uuid.UUID
    query: str
    mode: str
    total: int
    latency_ms: float
    vector_used: bool
    bm25_used: bool
    degraded_reason: str | None = None
    results: list[RetrievedChunkSchema]


class GenerateEmbeddingsResponse(BaseModel):
    repository_id: uuid.UUID
    version_id: uuid.UUID
    total_chunks: int
    reused_from_cache: int
    newly_embedded: int
    model_name: str
