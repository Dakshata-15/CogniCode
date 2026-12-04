"""Repository incremental synchronization audit log model."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Enum, ForeignKey, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base
from app.models.enums import SyncStatus, SyncTriggerType


class RepositorySyncEvent(Base):
    """Tracks webhook and manual git diff updates across commits."""

    __tablename__ = "repository_sync_events"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    repository_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False
    )
    trigger_type: Mapped[SyncTriggerType] = mapped_column(
        Enum(SyncTriggerType, name="sync_trigger_type_enum"), nullable=False
    )
    from_commit_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    to_commit_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    added_files: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    modified_files: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    deleted_files: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    change_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[SyncStatus] = mapped_column(
        Enum(SyncStatus, name="sync_status_enum"), default=SyncStatus.PENDING, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
