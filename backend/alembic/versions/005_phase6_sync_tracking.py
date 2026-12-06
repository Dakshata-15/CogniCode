"""Add incremental sync tracking columns, renamed files, delivery deduplication, and remote SHA cache.

Revision ID: 005_phase6_sync_tracking
Revises: 004_phase5_type_ref_enum
Create Date: 2026-12-06
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "005_phase6_sync_tracking"
down_revision: Union[str, None] = "004_phase5_type_ref_enum"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE sync_status_enum ADD VALUE IF NOT EXISTS 'IN_PROGRESS'")

    op.add_column("repositories", sa.Column("remote_head_sha", sa.String(length=64), nullable=True))
    op.add_column("repositories", sa.Column("remote_checked_at", sa.DateTime(timezone=True), nullable=True))

    op.add_column(
        "repository_sync_events",
        sa.Column(
            "version_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("repository_versions.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.add_column(
        "repository_sync_events",
        sa.Column("delivery_id", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "repository_sync_events",
        sa.Column("commit_message", sa.Text(), nullable=True),
    )
    op.add_column(
        "repository_sync_events",
        sa.Column("commit_author", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "repository_sync_events",
        sa.Column("renamed_files", postgresql.JSONB(), nullable=False, server_default="[]"),
    )
    op.add_column(
        "repository_sync_events",
        sa.Column("progress_pct", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "repository_sync_events",
        sa.Column("error_message", sa.Text(), nullable=True),
    )
    op.add_column(
        "repository_sync_events",
        sa.Column("stats_json", postgresql.JSONB(), nullable=False, server_default="{}"),
    )
    op.add_column(
        "repository_sync_events",
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_unique_constraint(
        "uq_repository_sync_events_delivery_id",
        "repository_sync_events",
        ["delivery_id"],
    )
    op.create_index(
        "idx_sync_events_repo_created",
        "repository_sync_events",
        ["repository_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("idx_sync_events_repo_created", table_name="repository_sync_events")
    op.drop_constraint(
        "uq_repository_sync_events_delivery_id",
        "repository_sync_events",
        type_="unique",
    )
    op.drop_column("repository_sync_events", "completed_at")
    op.drop_column("repository_sync_events", "stats_json")
    op.drop_column("repository_sync_events", "error_message")
    op.drop_column("repository_sync_events", "progress_pct")
    op.drop_column("repository_sync_events", "renamed_files")
    op.drop_column("repository_sync_events", "commit_author")
    op.drop_column("repository_sync_events", "commit_message")
    op.drop_column("repository_sync_events", "delivery_id")
    op.drop_column("repository_sync_events", "version_id")
    op.drop_column("repositories", "remote_checked_at")
    op.drop_column("repositories", "remote_head_sha")
