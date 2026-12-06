"""Benchmark questions and retrieval evaluation API endpoints."""

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.explorer import _get_active_version
from app.config import get_settings
from app.database import get_db
from app.evaluation.runner import run_retrieval_benchmark, seed_questions_from_file
from app.models.benchmark import BenchmarkQuestion, BenchmarkResult
from app.models.repository import Repository
from app.schemas.benchmark import (
    BenchmarkQuestionCreate,
    BenchmarkQuestionResponse,
    BenchmarkResultResponse,
    BenchmarkRunRequest,
    BenchmarkRunSummaryResponse,
    SkippedModeReport,
)

router = APIRouter(prefix="/benchmarks", tags=["benchmarks"])


@router.get("/questions", response_model=list[BenchmarkQuestionResponse])
async def list_benchmark_questions(
    repo_slug: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
) -> list[BenchmarkQuestionResponse]:
    """List manually verified benchmark questions stored in PostgreSQL."""
    stmt = select(BenchmarkQuestion).order_by(BenchmarkQuestion.created_at.asc())
    if repo_slug:
        stmt = stmt.where(BenchmarkQuestion.repo_slug == repo_slug)
    rows = list((await db.scalars(stmt)).all())
    return [BenchmarkQuestionResponse.model_validate(r) for r in rows]


@router.post(
    "/questions",
    response_model=BenchmarkQuestionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_benchmark_question(
    payload: BenchmarkQuestionCreate,
    db: AsyncSession = Depends(get_db),
) -> BenchmarkQuestionResponse:
    """Create a manually verified benchmark question."""
    row = BenchmarkQuestion(
        repository_id=payload.repository_id,
        repo_slug=payload.repo_slug,
        question=payload.question,
        expected_answer=payload.expected_answer,
        ground_truth_files=payload.ground_truth_files,
        ground_truth_ranges=payload.ground_truth_ranges,
        ground_truth_symbols=payload.ground_truth_symbols,
        expected_evidence_state=payload.expected_evidence_state,
        category=payload.category,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return BenchmarkQuestionResponse.model_validate(row)


@router.post("/seed")
async def seed_benchmark_questions(db: AsyncSession = Depends(get_db)) -> dict[str, int]:
    """Idempotently import questions from benchmark/questions.json into PostgreSQL."""
    inserted = await seed_questions_from_file(db)
    total = len(list((await db.scalars(select(BenchmarkQuestion.id))).all()))
    return {"inserted": inserted, "total": total}


@router.post("/run", response_model=BenchmarkRunSummaryResponse)
async def execute_benchmark(
    payload: BenchmarkRunRequest,
    db: AsyncSession = Depends(get_db),
) -> BenchmarkRunSummaryResponse:
    """Evaluate retrieval modes (BM25, Vector, Hybrid RRF) on a repository snapshot."""
    repo = await db.scalar(select(Repository).where(Repository.id == payload.repository_id))
    if repo is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Repository not found.")

    version = await _get_active_version(repo.id, db)

    # Ensure default benchmark file questions are loaded if table is empty
    await seed_questions_from_file(db)

    slug = payload.repo_slug_filter or f"{repo.owner}/{repo.name}"
    questions = list(
        (
            await db.scalars(
                select(BenchmarkQuestion).where(
                    (BenchmarkQuestion.repository_id == repo.id)
                    | (BenchmarkQuestion.repo_slug == slug)
                )
            )
        ).all()
    )
    if not questions:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No benchmark questions found for repository '{slug}'.",
        )

    outcome = await run_retrieval_benchmark(
        repository=repo,
        version=version,
        questions=questions,
        modes=payload.modes,
        run_name=payload.run_name,
        db=db,
        top_k=payload.top_k,
        rrf_k=payload.rrf_k,
        settings=get_settings(),
    )

    return BenchmarkRunSummaryResponse(
        repository_id=outcome.repository_id,
        version_id=outcome.version_id,
        questions_evaluated=outcome.questions_evaluated,
        status=outcome.status,
        results=[BenchmarkResultResponse.model_validate(r) for r in outcome.results],
        skipped_modes=[
            SkippedModeReport(
                mode=s.mode,
                reason=s.reason,
                status=s.status,
                retry_hint=s.retry_hint,
            )
            for s in outcome.skipped_modes
        ],
        mode_reports=[
            {
                "mode": m.mode,
                "status": m.status,
                "reason": m.reason,
                "retry_hint": m.retry_hint,
                "result_id": m.result_id,
            }
            for m in outcome.mode_reports
        ],
    )


@router.get("/results", response_model=list[BenchmarkResultResponse])
async def list_benchmark_results(
    db: AsyncSession = Depends(get_db),
) -> list[BenchmarkResultResponse]:
    """Return measured benchmark evaluation runs ordered newest-first."""
    rows = list(
        (
            await db.scalars(
                select(BenchmarkResult).order_by(BenchmarkResult.created_at.desc()).limit(50)
            )
        ).all()
    )
    return [BenchmarkResultResponse.model_validate(r) for r in rows]
