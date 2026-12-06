"""Pydantic schemas for retrieval benchmark questions and measured evaluation runs."""

from datetime import datetime
from typing import Any
import uuid

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import EvidenceStatus, RetrievalMode


class BenchmarkQuestionCreate(BaseModel):
    repository_id: uuid.UUID | None = None
    repo_slug: str = Field(..., min_length=3, max_length=255)
    question: str = Field(..., min_length=3, max_length=1000)
    expected_answer: str = Field(..., min_length=1)
    ground_truth_files: list[str] = Field(default_factory=list)
    ground_truth_ranges: list[dict[str, Any]] = Field(default_factory=list)
    ground_truth_symbols: list[str] = Field(default_factory=list)
    expected_evidence_state: EvidenceStatus = EvidenceStatus.VERIFIED
    category: str = Field(default="general", max_length=128)


class BenchmarkQuestionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    repository_id: uuid.UUID | None = None
    repo_slug: str
    question: str
    expected_answer: str
    ground_truth_files: list[str]
    ground_truth_ranges: list[dict[str, Any]]
    ground_truth_symbols: list[str]
    expected_evidence_state: EvidenceStatus
    category: str
    created_at: datetime


class BenchmarkRunRequest(BaseModel):
    repository_id: uuid.UUID
    run_name: str = Field(default="phase3-retrieval-eval", min_length=1, max_length=255)
    modes: list[RetrievalMode] = Field(
        default_factory=lambda: [
            RetrievalMode.BM25,
            RetrievalMode.VECTOR,
            RetrievalMode.HYBRID_RRF,
        ]
    )
    top_k: int = Field(default=5, ge=1, le=20)
    rrf_k: int = Field(default=60, ge=1, le=200)
    repo_slug_filter: str | None = None


class BenchmarkResultResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    run_name: str
    retrieval_mode: RetrievalMode
    config_json: dict[str, Any]
    recall_at_5: float
    mrr: float
    retrieval_latency_ms: float
    end_to_end_latency_ms: float | None = None
    citation_validity_rate: float
    citation_precision: float
    citation_relevance: float | None = None
    answer_correctness: float | None = None
    abstention_accuracy: float
    per_question_results: list[dict[str, Any]]
    created_at: datetime


class SkippedModeReport(BaseModel):
    mode: RetrievalMode
    reason: str
    status: str = "SKIPPED"
    retry_hint: str | None = None


class ModeEvaluationReport(BaseModel):
    mode: RetrievalMode
    status: str  # "COMPLETED" | "SKIPPED_QUOTA" | "DEGRADED" | "FAILED"
    reason: str | None = None
    retry_hint: str | None = None
    result_id: uuid.UUID | None = None


class BenchmarkRunSummaryResponse(BaseModel):
    repository_id: uuid.UUID
    version_id: uuid.UUID
    questions_evaluated: int
    status: str = "COMPLETED"  # "COMPLETED" | "DEGRADED" | "FAILED"
    results: list[BenchmarkResultResponse]
    skipped_modes: list[SkippedModeReport] = Field(default_factory=list)
    mode_reports: list[ModeEvaluationReport] = Field(default_factory=list)
