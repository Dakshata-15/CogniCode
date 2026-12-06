"""Add TYPE_REFERENCE to dependency_type_enum for AST type usages.

Revision ID: 004_phase5_type_ref_enum
Revises: 003_phase3_retrieval_metrics
Create Date: 2026-12-06
"""

from typing import Sequence, Union

from alembic import op

revision: str = "004_phase5_type_ref_enum"
down_revision: Union[str, None] = "003_phase3_retrieval_metrics"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE dependency_type_enum ADD VALUE IF NOT EXISTS 'TYPE_REFERENCE'")


def downgrade() -> None:
    pass
