"""Benchmark dataset and retrieval evaluation result models."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Enum, Float, ForeignKey, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base
from app.models.enums import EvidenceStatus, RetrievalMode


class BenchmarkQuestion(Base):
    """Manually verified evaluation question with ground-truth repository evidence."""

    __tablename__ = "benchmark_questions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    repository_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("repositories.id", ondelete="SET NULL"), nullable=True
    )
    repo_slug: Mapped[str] = mapped_column(String(255), nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    expected_answer: Mapped[str] = mapped_column(Text, nullable=False)
    ground_truth_files: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    ground_truth_ranges: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, nullable=False
    )
    ground_truth_symbols: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    expected_evidence_state: Mapped[EvidenceStatus] = mapped_column(
        Enum(EvidenceStatus, name="benchmark_evidence_status_enum"),
        default=EvidenceStatus.VERIFIED,
        nullable=False,
    )
    category: Mapped[str] = mapped_column(String(128), default="general", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class BenchmarkResult(Base):
    """Measured retrieval and citation evaluation metrics across system versions."""

    __tablename__ = "benchmark_results"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_name: Mapped[str] = mapped_column(String(255), nullable=False)
    retrieval_mode: Mapped[RetrievalMode] = mapped_column(
        Enum(RetrievalMode, name="retrieval_mode_enum"), nullable=False
    )
    config_json: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    recall_at_5: Mapped[float] = mapped_column(Float, nullable=False)
    mrr: Mapped[float] = mapped_column(Float, nullable=False)
    retrieval_latency_ms: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    end_to_end_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    citation_validity_rate: Mapped[float] = mapped_column(Float, nullable=False)
    citation_precision: Mapped[float] = mapped_column(Float, nullable=False)
    citation_relevance: Mapped[float | None] = mapped_column(Float, nullable=True)
    answer_correctness: Mapped[float | None] = mapped_column(Float, nullable=True)
    abstention_accuracy: Mapped[float] = mapped_column(Float, nullable=False)
    per_question_results: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
