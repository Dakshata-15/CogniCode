"""Repository incremental synchronization audit log model."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Enum, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base
from app.models.enums import SyncStatus, SyncTriggerType


class RepositorySyncEvent(Base):
    """Tracks webhook and manual git diff updates across commits."""

    __tablename__ = "repository_sync_events"
    __table_args__ = (
        Index("idx_sync_events_repo_created", "repository_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    repository_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False
    )
    version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("repository_versions.id", ondelete="SET NULL"), nullable=True
    )
    trigger_type: Mapped[SyncTriggerType] = mapped_column(
        Enum(SyncTriggerType, name="sync_trigger_type_enum"), nullable=False
    )
    delivery_id: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)
    from_commit_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    to_commit_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    commit_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    commit_author: Mapped[str | None] = mapped_column(String(255), nullable=True)
    added_files: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    modified_files: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    deleted_files: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    renamed_files: Mapped[list[dict[str, str]]] = mapped_column(JSONB, default=list, nullable=False)
    change_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[SyncStatus] = mapped_column(
        Enum(SyncStatus, name="sync_status_enum"), default=SyncStatus.PENDING, nullable=False
    )
    progress_pct: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    stats_json: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
