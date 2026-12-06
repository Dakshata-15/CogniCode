"""Pydantic schemas for Phase 6 repository update tracking, incremental sync, and GitHub webhooks."""

from datetime import datetime
from typing import Any
import uuid

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import SyncStatus, SyncTriggerType
from app.schemas.repository import RepositoryResponse, RepositoryVersionResponse


class RenamedFileSchema(BaseModel):
    old_path: str
    new_path: str


class CommitInfoSchema(BaseModel):
    sha: str
    message: str | None = None
    author: str | None = None
    committed_at: str | None = None
    html_url: str | None = None


class SyncEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    repository_id: uuid.UUID
    version_id: uuid.UUID | None = None
    trigger_type: SyncTriggerType
    delivery_id: str | None = None
    from_commit_sha: str | None = None
    to_commit_sha: str | None = None
    commit_message: str | None = None
    commit_author: str | None = None
    added_files: list[str] = Field(default_factory=list)
    modified_files: list[str] = Field(default_factory=list)
    deleted_files: list[str] = Field(default_factory=list)
    renamed_files: list[RenamedFileSchema] = Field(default_factory=list)
    change_summary: str | None = None
    status: SyncStatus
    progress_pct: int = 0
    error_message: str | None = None
    stats_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    completed_at: datetime | None = None


class UpdateCheckResponse(BaseModel):
    repository_id: uuid.UUID
    branch: str
    indexed_commit_sha: str | None = None
    remote_commit_sha: str
    has_updates: bool
    checked_at: datetime
    remote_commit: CommitInfoSchema
    added_files: list[str] = Field(default_factory=list)
    modified_files: list[str] = Field(default_factory=list)
    deleted_files: list[str] = Field(default_factory=list)
    renamed_files: list[RenamedFileSchema] = Field(default_factory=list)
    commits: list[CommitInfoSchema] = Field(default_factory=list)
    total_commits_ahead: int = 0
    compare_note: str | None = None


class SyncTriggerRequest(BaseModel):
    force: bool = False


class SyncTriggerResponse(BaseModel):
    status: str  # "queued" | "in_progress" | "up_to_date"
    message: str
    sync_event: SyncEventResponse | None = None
    indexed_commit_sha: str | None = None
    remote_commit_sha: str | None = None


class SyncStatusResponse(BaseModel):
    repository_id: uuid.UUID
    is_syncing: bool
    active_version_id: uuid.UUID | None = None
    indexed_commit_sha: str | None = None
    remote_head_sha: str | None = None
    remote_checked_at: datetime | None = None
    latest_sync_event: SyncEventResponse | None = None
    latest_version: RepositoryVersionResponse | None = None


class CommitCompareResponse(BaseModel):
    repository_id: uuid.UUID
    base_sha: str
    head_sha: str
    status: str
    ahead_by: int
    behind_by: int
    total_commits: int
    added_files: list[str] = Field(default_factory=list)
    modified_files: list[str] = Field(default_factory=list)
    deleted_files: list[str] = Field(default_factory=list)
    renamed_files: list[RenamedFileSchema] = Field(default_factory=list)
    commits: list[CommitInfoSchema] = Field(default_factory=list)


class RepositoryActivityResponse(BaseModel):
    repository: RepositoryResponse
    indexed_commit_sha: str | None = None
    remote_head_sha: str | None = None
    remote_checked_at: datetime | None = None
    has_pending_update: bool = False
    last_successful_sync_at: datetime | None = None
    current_sync: SyncEventResponse | None = None
    latest_sync_event: SyncEventResponse | None = None
    sync_history: list[SyncEventResponse] = Field(default_factory=list)
    versions: list[RepositoryVersionResponse] = Field(default_factory=list)


class WebhookAckResponse(BaseModel):
    status: str
    message: str
    event: str
    delivery_id: str | None = None
    repository_id: uuid.UUID | None = None
    sync_event_id: uuid.UUID | None = None
