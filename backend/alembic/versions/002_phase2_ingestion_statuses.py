"""Add Phase 2 ingestion stage values to version_status_enum.

Revision ID: 002_phase2_ingestion_statuses
Revises: 001_initial_schema
Create Date: 2026-12-04
"""

from typing import Sequence, Union

from alembic import op

revision: str = "002_phase2_ingestion_statuses"
down_revision: Union[str, None] = "001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE version_status_enum ADD VALUE IF NOT EXISTS 'DISCOVERING_FILES'")
        op.execute("ALTER TYPE version_status_enum ADD VALUE IF NOT EXISTS 'INDEXING'")
        op.execute("ALTER TYPE version_status_enum ADD VALUE IF NOT EXISTS 'COMPLETED'")


def downgrade() -> None:
    # PostgreSQL does not support dropping individual enum values cleanly without recreating the type.
    pass
