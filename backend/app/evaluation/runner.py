"""Benchmark runner comparing BM25, Vector, and Hybrid RRF retrieval against PostgreSQL."""

from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import time
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.embeddings.base import (
    EmbeddingConfigError,
    EmbeddingGenerationError,
    redact_secret_text,
)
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
_RETRY_HINT_RE = re.compile(r"retry in\s+([0-9]+h[0-9]+m|[0-9]+m|[0-9]+(?:\.[0-9]+)?s)", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class SkippedBenchmarkMode:
    mode: RetrievalMode
    reason: str
    status: str = "SKIPPED"
    retry_hint: str | None = None


@dataclass(slots=True)
class ModeEvaluationSummary:
    mode: RetrievalMode
    status: str  # "COMPLETED" | "SKIPPED_QUOTA" | "DEGRADED" | "FAILED"
    reason: str | None = None
    retry_hint: str | None = None
    result_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class BenchmarkRunOutcome:
    repository_id: uuid.UUID
    version_id: uuid.UUID
    questions_evaluated: int
    results: list[BenchmarkResult]
    skipped_modes: list[SkippedBenchmarkMode]
    status: str = "COMPLETED"
    mode_reports: list[ModeEvaluationSummary] = field(default_factory=list)


def _sanitize_benchmark_error(message: str, cfg: Settings) -> str:
    cleaned = redact_secret_text(message, cfg.openai_api_key)
    cleaned = redact_secret_text(cleaned, cfg.gemini_api_key)
    return cleaned


def _extract_retry_hint(message: str) -> str | None:
    match = _RETRY_HINT_RE.search(message)
    if match:
        return f"Retry after daily quota resets (~{match.group(1)})."
    if "per day" in message.lower() or "daily quota" in message.lower():
        return "Retry after the provider daily quota resets."
    return None


def _classify_vector_failure(
    exc: Exception,
    mode: RetrievalMode,
    cfg: Settings,
) -> tuple[str, str, str | None]:
    """Return (status, concise_reason, retry_hint) for vector/hybrid evaluation errors."""
    sanitized = _sanitize_benchmark_error(str(exc), cfg)
    lower = sanitized.lower()

    is_daily_quota = (
        "daily quota" in lower
        or "per day" in lower
        or ("429" in lower and ("quota" in lower or "resource_exhausted" in lower))
    )
    if is_daily_quota:
        retry_hint = _extract_retry_hint(sanitized)
        if mode == RetrievalMode.HYBRID_RRF:
            return (
                "DEGRADED",
                "Query embeddings are temporarily unavailable because the daily embedding quota has been exhausted. BM25 fallback is not recorded as Hybrid RRF.",
                retry_hint,
            )
        return (
            "SKIPPED_QUOTA",
            "Query embeddings are temporarily unavailable because the daily embedding quota has been exhausted.",
            retry_hint,
        )

    if isinstance(exc, (VectorUnavailableError, EmbeddingConfigError)):
        return ("DEGRADED", sanitized[:320], None)

    return ("FAILED", sanitized[:320], None)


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
    """Run measured retrieval evaluation across requested modes and persist only complete BenchmarkResult rows."""
    cfg = settings or get_settings()
    results: list[BenchmarkResult] = []
    skipped: list[SkippedBenchmarkMode] = []
    mode_reports: list[ModeEvaluationSummary] = []
    result_by_mode: dict[RetrievalMode, BenchmarkResult] = {}

    embedded_count = await count_version_embeddings(version.id, db)
    # Short-circuit repeated embedding API calls once quota/config failure is confirmed in this run
    cached_vector_abort: tuple[str, str, str | None] | None = None

    for mode in modes:
        if mode in {RetrievalMode.VECTOR, RetrievalMode.HYBRID_RRF, RetrievalMode.HYBRID_RERANK}:
            if not cfg.embedding_configured:
                reason = "Embedding provider API key is not configured; skipping live vector evaluation instead of fabricating scores."
                status_label = "DEGRADED"
                skipped.append(SkippedBenchmarkMode(mode=mode, reason=reason, status=status_label))
                mode_reports.append(ModeEvaluationSummary(mode=mode, status=status_label, reason=reason))
                continue
            if embedded_count == 0:
                reason = "Snapshot has 0 embeddings in pgvector; generate embeddings before running vector/hybrid benchmark."
                status_label = "DEGRADED"
                skipped.append(SkippedBenchmarkMode(mode=mode, reason=reason, status=status_label))
                mode_reports.append(ModeEvaluationSummary(mode=mode, status=status_label, reason=reason))
                continue
            if cached_vector_abort is not None and mode != RetrievalMode.HYBRID_RERANK:
                abort_status, abort_reason, abort_hint = cached_vector_abort
                effective_status = (
                    "DEGRADED"
                    if mode == RetrievalMode.HYBRID_RRF and abort_status == "SKIPPED_QUOTA"
                    else abort_status
                )
                effective_reason = (
                    "Query embeddings are unavailable due to daily quota exhaustion; BM25 fallback results are not recorded as Hybrid RRF."
                    if mode == RetrievalMode.HYBRID_RRF and abort_status == "SKIPPED_QUOTA"
                    else abort_reason
                )
                skipped.append(
                    SkippedBenchmarkMode(
                        mode=mode,
                        reason=effective_reason,
                        status=effective_status,
                        retry_hint=abort_hint,
                    )
                )
                mode_reports.append(
                    ModeEvaluationSummary(
                        mode=mode,
                        status=effective_status,
                        reason=effective_reason,
                        retry_hint=abort_hint,
                    )
                )
                continue

        if mode == RetrievalMode.HYBRID_RERANK:
            reason = "Cross-encoder reranking is optional and disabled in baseline configuration."
            skipped.append(SkippedBenchmarkMode(mode=mode, reason=reason, status="DEGRADED"))
            mode_reports.append(ModeEvaluationSummary(mode=mode, status="DEGRADED", reason=reason))
            continue

        recalls: list[float] = []
        recalls_10: list[float] = []
        rrs: list[float] = []
        latencies: list[float] = []
        per_question: list[dict] = []
        abort_tuple: tuple[str, str, str | None] | None = None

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
                abort_tuple = _classify_vector_failure(exc, mode, cfg)
                if abort_tuple[0] in {"SKIPPED_QUOTA", "DEGRADED"}:
                    cached_vector_abort = (
                        "SKIPPED_QUOTA" if abort_tuple[0] == "SKIPPED_QUOTA" or "quota" in abort_tuple[1].lower() else abort_tuple[0],
                        abort_tuple[1],
                        abort_tuple[2],
                    )
                break
            except Exception as exc:  # noqa: BLE001
                abort_tuple = ("FAILED", _sanitize_benchmark_error(str(exc), cfg)[:320] or type(exc).__name__, None)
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

        if abort_tuple is not None:
            abort_status, abort_reason, abort_hint = abort_tuple
            # Never record incomplete or fallback evaluations as valid BenchmarkResult rows
            skipped.append(
                SkippedBenchmarkMode(
                    mode=mode,
                    reason=abort_reason,
                    status=abort_status,
                    retry_hint=abort_hint,
                )
            )
            mode_reports.append(
                ModeEvaluationSummary(
                    mode=mode,
                    status=abort_status,
                    reason=abort_reason,
                    retry_hint=abort_hint,
                )
            )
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
                "embedding_provider": cfg.resolved_embedding_provider if mode != RetrievalMode.BM25 else "bm25",
                "embedding_model": cfg.resolved_embedding_model if mode != RetrievalMode.BM25 else "rank-bm25",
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
        result_by_mode[mode] = row
        mode_reports.append(ModeEvaluationSummary(mode=mode, status="COMPLETED"))

    if results:
        await db.commit()
        for row in results:
            await db.refresh(row)
        for rep in mode_reports:
            if rep.status == "COMPLETED" and rep.mode in result_by_mode:
                rep.result_id = result_by_mode[rep.mode].id

    if not results and mode_reports:
        overall_status = "FAILED"
    elif skipped:
        overall_status = "DEGRADED"
    else:
        overall_status = "COMPLETED"

    return BenchmarkRunOutcome(
        repository_id=repository.id,
        version_id=version.id,
        questions_evaluated=len(questions),
        results=results,
        skipped_modes=skipped,
        status=overall_status,
        mode_reports=mode_reports,
    )
