"""Benchmark runner comparing BM25, Vector, and Hybrid RRF retrieval against PostgreSQL."""

from dataclasses import dataclass
import json
from pathlib import Path
import time
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.embeddings.openai_embedder import EmbeddingConfigError, EmbeddingGenerationError
from app.evaluation.metrics import (
    compute_recall_at_k,
    compute_reciprocal_rank,
    deduplicated_file_ranking,
)
from app.models.benchmark import BenchmarkQuestion, BenchmarkResult
from app.models.enums import EvidenceStatus, RetrievalMode
from app.models.repository import Repository, RepositoryVersion
from app.retrieval.bm25_retriever import search_bm25
from app.retrieval.hybrid_rrf import search_hybrid_rrf
from app.retrieval.vector_retriever import (
    VectorUnavailableError,
    count_version_embeddings,
    search_vector,
)

DEFAULT_QUESTIONS_PATH = Path(__file__).resolve().parents[3] / "benchmark" / "questions.json"


@dataclass(frozen=True, slots=True)
class SkippedBenchmarkMode:
    mode: RetrievalMode
    reason: str


@dataclass(frozen=True, slots=True)
class BenchmarkRunOutcome:
    repository_id: uuid.UUID
    version_id: uuid.UUID
    questions_evaluated: int
    results: list[BenchmarkResult]
    skipped_modes: list[SkippedBenchmarkMode]


async def seed_questions_from_file(
    db: AsyncSession,
    questions_path: Path | None = None,
    repository_id: uuid.UUID | None = None,
) -> int:
    """Idempotently load benchmark questions from benchmark/questions.json into PostgreSQL."""
    path = questions_path or DEFAULT_QUESTIONS_PATH
    if not path.is_file():
        return 0

    raw_items = json.loads(path.read_text(encoding="utf-8"))
    existing_keys = set(
        (
            await db.execute(
                select(BenchmarkQuestion.repo_slug, BenchmarkQuestion.question)
            )
        ).all()
    )

    inserted = 0
    for item in raw_items:
        slug = str(item["repo_slug"])
        question_text = str(item["question"])
        if (slug, question_text) in existing_keys:
            continue
        db.add(
            BenchmarkQuestion(
                repository_id=repository_id,
                repo_slug=slug,
                question=question_text,
                expected_answer=str(item.get("expected_answer", "")),
                ground_truth_files=list(item.get("ground_truth_files", [])),
                ground_truth_ranges=list(item.get("ground_truth_ranges", [])),
                ground_truth_symbols=list(item.get("ground_truth_symbols", [])),
                expected_evidence_state=EvidenceStatus(
                    item.get("expected_evidence_state", EvidenceStatus.VERIFIED.value)
                ),
                category=str(item.get("category", "general")),
            )
        )
        existing_keys.add((slug, question_text))
        inserted += 1

    if inserted > 0:
        await db.commit()
    return inserted


async def run_retrieval_benchmark(
    repository: Repository,
    version: RepositoryVersion,
    questions: list[BenchmarkQuestion],
    modes: list[RetrievalMode],
    run_name: str,
    db: AsyncSession,
    top_k: int = 5,
    rrf_k: int = 60,
    settings: Settings | None = None,
) -> BenchmarkRunOutcome:
    """Run measured retrieval evaluation across requested modes and persist BenchmarkResult rows."""
    cfg = settings or get_settings()
    results: list[BenchmarkResult] = []
    skipped: list[SkippedBenchmarkMode] = []

    embedded_count = await count_version_embeddings(version.id, db)

    for mode in modes:
        if mode in {RetrievalMode.VECTOR, RetrievalMode.HYBRID_RRF, RetrievalMode.HYBRID_RERANK}:
            if not cfg.embedding_configured:
                skipped.append(
                    SkippedBenchmarkMode(
                        mode=mode,
                        reason="Embedding provider API key is not configured; skipping live vector evaluation instead of fabricating scores.",
                    )
                )
                continue
            if embedded_count == 0:
                skipped.append(
                    SkippedBenchmarkMode(
                        mode=mode,
                        reason="Snapshot has 0 embeddings in pgvector; generate embeddings before running vector/hybrid benchmark.",
                    )
                )
                continue

        if mode == RetrievalMode.HYBRID_RERANK:
            skipped.append(
                SkippedBenchmarkMode(
                    mode=mode,
                    reason="Cross-encoder reranking is optional and disabled in Phase 3 baseline.",
                )
            )
            continue

        recalls: list[float] = []
        recalls_10: list[float] = []
        rrs: list[float] = []
        latencies: list[float] = []
        per_question: list[dict] = []
        aborted_reason: str | None = None

        for q in questions:
            t0 = time.perf_counter()
            try:
                if mode == RetrievalMode.BM25:
                    hits = await search_bm25(
                        repository_id=repository.id,
                        version_id=version.id,
                        query=q.question,
                        db=db,
                        top_k=max(top_k, 10),
                    )
                elif mode == RetrievalMode.VECTOR:
                    hits = await search_vector(
                        repository_id=repository.id,
                        version_id=version.id,
                        query=q.question,
                        db=db,
                        top_k=max(top_k, 10),
                        settings=cfg,
                    )
                else:
                    outcome = await search_hybrid_rrf(
                        repository_id=repository.id,
                        version_id=version.id,
                        query=q.question,
                        db=db,
                        top_k=max(top_k, 10),
                        rrf_k=rrf_k,
                        settings=cfg,
                        allow_bm25_fallback=False,
                    )
                    hits = outcome.results
            except (VectorUnavailableError, EmbeddingConfigError, EmbeddingGenerationError) as exc:
                aborted_reason = str(exc)
                break

            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            retrieved_files = [h.file_path for h in hits]
            recall_k = compute_recall_at_k(retrieved_files, q.ground_truth_files, k=top_k)
            recall_10 = compute_recall_at_k(retrieved_files, q.ground_truth_files, k=10)
            rr = compute_reciprocal_rank(retrieved_files, q.ground_truth_files)

            recalls.append(recall_k)
            recalls_10.append(recall_10)
            rrs.append(rr)
            latencies.append(elapsed_ms)

            per_question.append(
                {
                    "question_id": str(q.id),
                    "question": q.question,
                    "category": q.category,
                    "ground_truth_files": q.ground_truth_files,
                    "top_retrieved_files": deduplicated_file_ranking(retrieved_files)[:top_k],
                    "recall_at_5": round(recall_k, 4),
                    "recall_at_10": round(recall_10, 4),
                    "reciprocal_rank": round(rr, 4),
                    "latency_ms": round(elapsed_ms, 2),
                }
            )

        if aborted_reason is not None:
            skipped.append(SkippedBenchmarkMode(mode=mode, reason=aborted_reason))
            continue

        avg_recall = round(sum(recalls) / len(recalls), 4) if recalls else 0.0
        avg_recall_10 = round(sum(recalls_10) / len(recalls_10), 4) if recalls_10 else 0.0
        avg_mrr = round(sum(rrs) / len(rrs), 4) if rrs else 0.0
        avg_latency = round(sum(latencies) / len(latencies), 2) if latencies else 0.0

        row = BenchmarkResult(
            run_name=run_name,
            retrieval_mode=mode,
            config_json={
                "repository_id": str(repository.id),
                "repo_slug": f"{repository.owner}/{repository.name}",
                "version_id": str(version.id),
                "commit_sha": version.commit_sha,
                "top_k": top_k,
                "rrf_k": rrf_k,
                "questions_count": len(per_question),
                "recall_at_10": avg_recall_10,
                "embedding_provider": cfg.resolved_embedding_provider,
                "embedding_model": cfg.resolved_embedding_model,
            },
            recall_at_5=avg_recall,
            mrr=avg_mrr,
            retrieval_latency_ms=avg_latency,
            citation_validity_rate=0.0,  # Phase 4 measures citation verification
            citation_precision=0.0,
            abstention_accuracy=0.0,
            per_question_results=per_question,
        )
        db.add(row)
        results.append(row)

    if results:
        await db.commit()
        for row in results:
            await db.refresh(row)

    return BenchmarkRunOutcome(
        repository_id=repository.id,
        version_id=version.id,
        questions_evaluated=len(questions),
        results=results,
        skipped_modes=skipped,
    )
