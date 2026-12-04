"""Add content_hash to code_chunks and latency/relevance metrics to benchmark_results.

Revision ID: 003_phase3_chunk_hash_and_benchmark_metrics
Revises: 002_phase2_ingestion_statuses
Create Date: 2026-12-04
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "003_phase3_retrieval_metrics"
down_revision: Union[str, None] = "002_phase2_ingestion_statuses"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("code_chunks", sa.Column("content_hash", sa.String(64), nullable=True))
    op.create_index("idx_code_chunks_content_hash", "code_chunks", ["content_hash"])

    op.add_column(
        "benchmark_results",
        sa.Column("retrieval_latency_ms", sa.Float(), nullable=False, server_default="0"),
    )
    op.add_column(
        "benchmark_results",
        sa.Column("end_to_end_latency_ms", sa.Float(), nullable=True),
    )
    op.add_column(
        "benchmark_results",
        sa.Column("citation_relevance", sa.Float(), nullable=True),
    )
    op.add_column(
        "benchmark_results",
        sa.Column("answer_correctness", sa.Float(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("benchmark_results", "answer_correctness")
    op.drop_column("benchmark_results", "citation_relevance")
    op.drop_column("benchmark_results", "end_to_end_latency_ms")
    op.drop_column("benchmark_results", "retrieval_latency_ms")
    op.drop_index("idx_code_chunks_content_hash", table_name="code_chunks")
    op.drop_column("code_chunks", "content_hash")
