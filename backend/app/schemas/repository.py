"""Repository and version snapshot API schemas."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import VersionStatus


class RepositoryCreateRequest(BaseModel):
    url: str = Field(..., min_length=10, max_length=500, examples=["https://github.com/spring-projects/spring-petclinic"])
    default_branch: str | None = Field(default=None, max_length=255)


class RepositoryVersionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    repository_id: uuid.UUID
    commit_sha: str
    status: VersionStatus
    progress_pct: int
    error_message: str | None = None
    languages_json: dict[str, Any] = Field(default_factory=dict)
    stats_json: dict[str, Any] = Field(default_factory=dict)
    indexed_at: datetime | None = None
    created_at: datetime


class RepositoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    url: str
    owner: str
    name: str
    default_branch: str
    description: str | None = None
    is_private: bool
    active_version_id: uuid.UUID | None = None
    remote_head_sha: str | None = None
    remote_checked_at: datetime | None = None
    latest_version: RepositoryVersionResponse | None = None
    created_at: datetime
    updated_at: datetime


class RepositoryListResponse(BaseModel):
    items: list[RepositoryResponse]
    total: int
