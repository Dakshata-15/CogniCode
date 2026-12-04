"""Initial CogniCode schema with pgvector extension.

Revision ID: 001_initial_schema
Revises:
Create Date: 2026-12-04
"""

from typing import Sequence, Union

import pgvector.sqlalchemy
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "001_initial_schema"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto")

    op.create_table(
        "repositories",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("url", sa.Text(), nullable=False, unique=True),
        sa.Column("owner", sa.String(255), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("default_branch", sa.String(255), nullable=False, server_default="main"),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("is_private", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("active_version_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )

    op.create_table(
        "repository_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "repository_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("repositories.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("commit_sha", sa.String(64), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "QUEUED",
                "CLONING",
                "PARSING",
                "EMBEDDING",
                "READY",
                "FAILED",
                name="version_status_enum",
            ),
            nullable=False,
            server_default="QUEUED",
        ),
        sa.Column("progress_pct", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("languages_json", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("stats_json", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("indexed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("repository_id", "commit_sha", name="uq_repo_version_commit"),
    )

    op.create_foreign_key(
        "fk_repo_active_version",
        "repositories",
        "repository_versions",
        ["active_version_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.create_table(
        "indexed_files",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "version_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("repository_versions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("file_path", sa.Text(), nullable=False),
        sa.Column("language", sa.String(64), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("line_count", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("is_important", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("version_id", "file_path", name="uq_indexed_file_version_path"),
    )
    op.create_index("idx_indexed_files_version_path", "indexed_files", ["version_id", "file_path"])

    op.create_table(
        "symbols",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "version_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("repository_versions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "file_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("indexed_files.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("qualified_name", sa.Text(), nullable=False),
        sa.Column(
            "symbol_type",
            sa.Enum(
                "CLASS",
                "FUNCTION",
                "METHOD",
                "INTERFACE",
                "CONTROLLER",
                "SERVICE",
                "REPOSITORY",
                "ENTITY",
                "ENDPOINT",
                name="symbol_type_enum",
            ),
            nullable=False,
        ),
        sa.Column("annotations", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("signature", sa.Text(), nullable=True),
        sa.Column("start_line", sa.Integer(), nullable=False),
        sa.Column("end_line", sa.Integer(), nullable=False),
        sa.Column(
            "parent_symbol_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("symbols.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index("idx_symbols_version_type", "symbols", ["version_id", "symbol_type"])

    op.create_table(
        "dependencies",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "version_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("repository_versions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "source_file_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("indexed_files.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "source_symbol_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("symbols.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "target_file_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("indexed_files.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "target_symbol_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("symbols.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("target_name", sa.Text(), nullable=False),
        sa.Column(
            "dependency_type",
            sa.Enum(
                "IMPORT",
                "CALL",
                "INJECTS",
                "EXTENDS",
                "IMPLEMENTS",
                "HTTP_ROUTE",
                "DATA_ACCESS",
                name="dependency_type_enum",
            ),
            nullable=False,
        ),
        sa.Column(
            "confidence",
            sa.Enum("VERIFIED_STATIC", "INFERRED", name="dependency_confidence_enum"),
            nullable=False,
            server_default="VERIFIED_STATIC",
        ),
        sa.Column("evidence_line", sa.Integer(), nullable=False),
    )
    op.create_index("idx_deps_version_source", "dependencies", ["version_id", "source_file_id"])
    op.create_index("idx_deps_version_target", "dependencies", ["version_id", "target_file_id"])

    op.create_table(
        "code_chunks",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "version_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("repository_versions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "file_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("indexed_files.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "symbol_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("symbols.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("language", sa.String(64), nullable=False),
        sa.Column("file_path", sa.Text(), nullable=False),
        sa.Column("symbol_name", sa.String(255), nullable=True),
        sa.Column("chunk_type", sa.String(64), nullable=False),
        sa.Column("start_line", sa.Integer(), nullable=False),
        sa.Column("end_line", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("token_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("metadata_json", postgresql.JSONB(), nullable=False, server_default="{}"),
    )
    op.create_index("idx_code_chunks_version_path", "code_chunks", ["version_id", "file_path"])

    op.create_table(
        "embeddings",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "chunk_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("code_chunks.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column(
            "version_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("repository_versions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("model_name", sa.String(128), nullable=False),
        sa.Column("embedding", pgvector.sqlalchemy.Vector(1536), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("idx_embeddings_version_id", "embeddings", ["version_id"])
    op.create_index(
        "idx_embeddings_hnsw_cosine",
        "embeddings",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_with={"m": 16, "ef_construction": 64},
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )

    op.create_table(
        "conversations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "repository_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("repositories.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "version_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("repository_versions.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("title", sa.String(255), nullable=False, server_default="New Conversation"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )

    op.create_table(
        "messages",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "conversation_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("conversations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role", sa.Enum("USER", "ASSISTANT", name="message_role_enum"), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column(
            "evidence_status",
            sa.Enum(
                "VERIFIED",
                "PARTIALLY_VERIFIED",
                "INSUFFICIENT_EVIDENCE",
                name="evidence_status_enum",
            ),
            nullable=True,
        ),
        sa.Column("citations_json", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("retrieval_debug_json", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )

    op.create_table(
        "repository_sync_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "repository_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("repositories.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "trigger_type",
            sa.Enum("WEBHOOK", "MANUAL", name="sync_trigger_type_enum"),
            nullable=False,
        ),
        sa.Column("from_commit_sha", sa.String(64), nullable=True),
        sa.Column("to_commit_sha", sa.String(64), nullable=True),
        sa.Column("added_files", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("modified_files", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("deleted_files", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("change_summary", sa.Text(), nullable=True),
        sa.Column(
            "status",
            sa.Enum("PENDING", "COMPLETED", "FAILED", name="sync_status_enum"),
            nullable=False,
            server_default="PENDING",
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )

    op.create_table(
        "github_action_proposals",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "repository_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("repositories.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "action_type",
            sa.Enum("CREATE_ISSUE", "CREATE_DRAFT_PR", "SUGGEST_PATCH", name="proposal_action_type_enum"),
            nullable=False,
        ),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("payload_json", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("citations_json", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column(
            "status",
            sa.Enum(
                "PENDING_APPROVAL",
                "APPROVED",
                "REJECTED",
                "EXECUTED",
                "FAILED",
                name="proposal_status_enum",
            ),
            nullable=False,
            server_default="PENDING_APPROVAL",
        ),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )

    op.create_table(
        "github_action_logs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "proposal_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("github_action_proposals.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("mcp_tool_name", sa.String(128), nullable=False),
        sa.Column("request_summary", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("response_summary", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("github_url", sa.Text(), nullable=True),
        sa.Column(
            "status",
            sa.Enum("SUCCESS", "ERROR", name="action_log_status_enum"),
            nullable=False,
        ),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("executed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )

    op.create_table(
        "benchmark_questions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "repository_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("repositories.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("repo_slug", sa.String(255), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("expected_answer", sa.Text(), nullable=False),
        sa.Column("ground_truth_files", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("ground_truth_ranges", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("ground_truth_symbols", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column(
            "expected_evidence_state",
            sa.Enum(
                "VERIFIED",
                "PARTIALLY_VERIFIED",
                "INSUFFICIENT_EVIDENCE",
                name="benchmark_evidence_status_enum",
            ),
            nullable=False,
            server_default="VERIFIED",
        ),
        sa.Column("category", sa.String(128), nullable=False, server_default="general"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )

    op.create_table(
        "benchmark_results",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("run_name", sa.String(255), nullable=False),
        sa.Column(
            "retrieval_mode",
            sa.Enum("BM25", "VECTOR", "HYBRID_RRF", "HYBRID_RERANK", name="retrieval_mode_enum"),
            nullable=False,
        ),
        sa.Column("config_json", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("recall_at_5", sa.Float(), nullable=False),
        sa.Column("mrr", sa.Float(), nullable=False),
        sa.Column("citation_validity_rate", sa.Float(), nullable=False),
        sa.Column("citation_precision", sa.Float(), nullable=False),
        sa.Column("abstention_accuracy", sa.Float(), nullable=False),
        sa.Column("per_question_results", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    for table in [
        "benchmark_results",
        "benchmark_questions",
        "github_action_logs",
        "github_action_proposals",
        "repository_sync_events",
        "messages",
        "conversations",
        "embeddings",
        "code_chunks",
        "dependencies",
        "symbols",
        "indexed_files",
    ]:
        op.drop_table(table)

    op.drop_constraint("fk_repo_active_version", "repositories", type_="foreignkey")
    op.drop_table("repository_versions")
    op.drop_table("repositories")
