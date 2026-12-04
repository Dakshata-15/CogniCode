"""Shared dataclasses for retrieval results and hybrid search responses."""

from dataclasses import dataclass
import uuid


@dataclass(slots=True)
class RetrievedChunk:
    """Retrieved code chunk with provenance and scoring metadata."""

    chunk_id: uuid.UUID
    repository_id: uuid.UUID
    version_id: uuid.UUID
    file_path: str
    language: str
    symbol_name: str | None
    chunk_type: str
    start_line: int
    end_line: int
    content: str
    score: float
    retrieval_method: str  # "bm25", "vector", "hybrid_rrf"
    bm25_score: float | None = None
    bm25_rank: int | None = None
    vector_score: float | None = None
    vector_rank: int | None = None
    rrf_score: float | None = None
