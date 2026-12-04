"""Pydantic schemas for Repository Explorer endpoints."""

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import DependencyConfidence, DependencyType, SymbolType


class SymbolSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    qualified_name: str
    symbol_type: SymbolType
    annotations: list[str] = Field(default_factory=list)
    signature: str | None = None
    start_line: int
    end_line: int
    parent_symbol_id: uuid.UUID | None = None


class FileDependencySummary(BaseModel):
    target_name: str
    target_file_path: str | None = None
    dependency_type: DependencyType
    confidence: DependencyConfidence
    evidence_line: int


class TreeNode(BaseModel):
    name: str
    path: str
    node_type: Literal["dir", "file"]
    language: str | None = None
    line_count: int | None = None
    is_important: bool = False
    symbol_count: int = 0
    children: list["TreeNode"] = Field(default_factory=list)


class RepositoryTreeResponse(BaseModel):
    repository_id: uuid.UUID
    version_id: uuid.UUID
    commit_sha: str
    total_files: int
    languages: dict[str, int] = Field(default_factory=dict)
    tree: list[TreeNode]


class FileContentResponse(BaseModel):
    repository_id: uuid.UUID
    version_id: uuid.UUID
    file_path: str
    language: str
    sha256: str
    size_bytes: int
    line_count: int
    is_important: bool
    content: str
    symbols: list[SymbolSummary] = Field(default_factory=list)
    dependencies: list[FileDependencySummary] = Field(default_factory=list)


class ExplorerSearchHit(BaseModel):
    hit_type: Literal["file", "symbol"]
    file_path: str
    language: str
    symbol_name: str | None = None
    symbol_type: SymbolType | None = None
    start_line: int | None = None
    end_line: int | None = None


class ExplorerSearchResponse(BaseModel):
    query: str
    hits: list[ExplorerSearchHit]
