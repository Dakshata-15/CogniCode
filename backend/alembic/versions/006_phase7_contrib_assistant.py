"""Add Phase 7 contribution_sessions table, proposal action enum types, and proposal contribution_id FK.

Revision ID: 006_phase7_contrib_assistant
Revises: 005_phase6_sync_tracking
Create Date: 2026-12-06
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "006_phase7_contrib_assistant"
down_revision: Union[str, None] = "005_phase6_sync_tracking"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE proposal_action_type_enum ADD VALUE IF NOT EXISTS 'CREATE_BRANCH'")
        op.execute("ALTER TYPE proposal_action_type_enum ADD VALUE IF NOT EXISTS 'APPLY_PATCH'")
        op.execute("ALTER TYPE proposal_action_type_enum ADD VALUE IF NOT EXISTS 'CREATE_COMMIT'")
        op.execute("ALTER TYPE proposal_action_type_enum ADD VALUE IF NOT EXISTS 'CREATE_PR'")

    op.create_table(
        "contribution_sessions",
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
        sa.Column("issue_number", sa.Integer(), nullable=False),
        sa.Column("issue_url", sa.Text(), nullable=False),
        sa.Column("issue_title", sa.String(length=500), nullable=False),
        sa.Column("issue_data_json", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("issue_analysis_json", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("investigation_json", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("solution_json", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("patch_json", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("test_results_json", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("status", sa.String(length=64), nullable=False, server_default="ISSUE_ANALYZED"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index(
        "idx_contrib_sessions_repo_created",
        "contribution_sessions",
        ["repository_id", "created_at"],
    )

    op.add_column(
        "github_action_proposals",
        sa.Column(
            "contribution_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("contribution_sessions.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("github_action_proposals", "contribution_id")
    op.drop_index("idx_contrib_sessions_repo_created", table_name="contribution_sessions")
    op.drop_table("contribution_sessions")
