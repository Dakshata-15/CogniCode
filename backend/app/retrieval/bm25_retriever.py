"""Snapshot-scoped BM25 keyword retriever for code identifiers and natural-language queries."""

from collections import OrderedDict
from dataclasses import dataclass
import uuid

from rank_bm25 import BM25Okapi
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.repository import CodeChunk
from app.retrieval.tokenizer import tokenize_code_text
from app.retrieval.types import RetrievedChunk


@dataclass(slots=True)
class _CachedChunkRecord:
    chunk_id: uuid.UUID
    file_path: str
    language: str
    symbol_name: str | None
    chunk_type: str
    start_line: int
    end_line: int
    content: str


@dataclass(slots=True)
class _BM25SnapshotIndex:
    records: list[_CachedChunkRecord]
    corpus_token_sets: list[set[str]]
    bm25: BM25Okapi


# Bounded LRU cache keyed by version_id (each snapshot is immutable once indexed)
_INDEX_CACHE: OrderedDict[uuid.UUID, _BM25SnapshotIndex] = OrderedDict()
_MAX_CACHED_VERSIONS = 16


def invalidate_bm25_cache(version_id: uuid.UUID | None = None) -> None:
    """Evict one or all cached BM25 snapshot indexes."""
    if version_id is None:
        _INDEX_CACHE.clear()
    else:
        _INDEX_CACHE.pop(version_id, None)


def _build_weighted_tokens(chunk: _CachedChunkRecord) -> list[str]:
    """Build document tokens weighting symbol names and file paths higher than body lines."""
    path_tokens = tokenize_code_text(chunk.file_path)
    sym_tokens = tokenize_code_text(chunk.symbol_name or "")
    body_tokens = tokenize_code_text(chunk.content)
    # Repeat symbol and path tokens modestly so exact symbol/path hits rank reliably
    return (sym_tokens * 3) + (path_tokens * 2) + body_tokens


async def _load_or_build_index(
    version_id: uuid.UUID,
    db: AsyncSession,
) -> _BM25SnapshotIndex | None:
    cached = _INDEX_CACHE.get(version_id)
    if cached is not None:
        _INDEX_CACHE.move_to_end(version_id)
        return cached

    rows = list(
        (
            await db.scalars(
                select(CodeChunk)
                .where(CodeChunk.version_id == version_id)
                .order_by(CodeChunk.file_path.asc(), CodeChunk.chunk_index.asc())
            )
        ).all()
    )
    if not rows:
        return None

    records = [
        _CachedChunkRecord(
            chunk_id=r.id,
            file_path=r.file_path,
            language=r.language,
            symbol_name=r.symbol_name,
            chunk_type=r.chunk_type,
            start_line=r.start_line,
            end_line=r.end_line,
            content=r.content,
        )
        for r in rows
    ]
    corpus = [_build_weighted_tokens(rec) or ["_empty_"] for rec in records]
    corpus_token_sets = [set(doc) for doc in corpus]
    index = _BM25SnapshotIndex(
        records=records,
        corpus_token_sets=corpus_token_sets,
        bm25=BM25Okapi(corpus),
    )
    _INDEX_CACHE[version_id] = index
    if len(_INDEX_CACHE) > _MAX_CACHED_VERSIONS:
        _INDEX_CACHE.popitem(last=False)
    return index


async def search_bm25(
    repository_id: uuid.UUID,
    version_id: uuid.UUID,
    query: str,
    db: AsyncSession,
    top_k: int = 10,
) -> list[RetrievedChunk]:
    """Run BM25 retrieval strictly scoped to (repository_id, version_id)."""
    query_tokens = tokenize_code_text(query)
    if not query_tokens:
        return []

    index = await _load_or_build_index(version_id, db)
    if index is None:
        return []

    raw_scores = index.bm25.get_scores(query_tokens)
    q_lower = query.strip().lower()
    query_token_set = set(query_tokens)

    scored_indices: list[tuple[int, float]] = []
    for idx, base_score in enumerate(raw_scores):
        rec = index.records[idx]
        doc_tokens = index.corpus_token_sets[idx]
        overlap_count = len(query_token_set & doc_tokens)
        score = float(base_score)

        # Lexical fallback for tiny snapshots (<= 3 chunks) where BM25Okapi IDF collapses to <= 0
        if score <= 0 and overlap_count > 0 and len(index.records) <= 3:
            score = round(0.25 * (overlap_count / len(query_token_set)), 6)

        if score > 0 or (rec.symbol_name and q_lower in rec.symbol_name.lower()) or (q_lower in rec.file_path.lower()):
            if rec.symbol_name and rec.symbol_name.lower() == q_lower:
                score += 2.5
            elif rec.symbol_name and q_lower in rec.symbol_name.lower():
                score += 1.0
            elif q_lower in rec.file_path.lower():
                score += 0.5
            if score > 0:
                scored_indices.append((idx, score))

    scored_indices.sort(key=lambda pair: (-pair[1], index.records[pair[0]].file_path, index.records[pair[0]].start_line))

    results: list[RetrievedChunk] = []
    for rank, (idx, score) in enumerate(scored_indices[:top_k], start=1):
        rec = index.records[idx]
        results.append(
            RetrievedChunk(
                chunk_id=rec.chunk_id,
                repository_id=repository_id,
                version_id=version_id,
                file_path=rec.file_path,
                language=rec.language,
                symbol_name=rec.symbol_name,
                chunk_type=rec.chunk_type,
                start_line=rec.start_line,
                end_line=rec.end_line,
                content=rec.content,
                score=round(score, 6),
                retrieval_method="bm25",
                bm25_score=round(score, 6),
                bm25_rank=rank,
            )
        )
    return results
