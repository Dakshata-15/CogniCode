"""Pydantic schemas for repository-scoped AI Code Chat and verified citations."""

from datetime import datetime
from typing import Any
import uuid

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import EvidenceStatus, MessageRole


class ConversationCreateRequest(BaseModel):
    title: str | None = Field(default=None, max_length=255)


class ConversationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    repository_id: uuid.UUID
    version_id: uuid.UUID | None = None
    title: str
    created_at: datetime
    updated_at: datetime


class CitationSchema(BaseModel):
    file_path: str
    start_line: int
    end_line: int
    quoted_snippet: str
    explanation: str
    claim_statement: str
    claim_type: str
    verified: bool = True


class MessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    conversation_id: uuid.UUID
    role: MessageRole
    content: str
    evidence_status: EvidenceStatus | None = None
    citations_json: list[dict[str, Any]] = Field(default_factory=list)
    retrieval_debug_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class AskQuestionRequest(BaseModel):
    question: str = Field(..., min_length=2, max_length=2000)
    top_k: int = Field(default=8, ge=1, le=20)


class AskQuestionResponse(BaseModel):
    conversation_id: uuid.UUID
    user_message: MessageResponse
    assistant_message: MessageResponse
    evidence_status: EvidenceStatus
    citations: list[CitationSchema]
    rejected_citations: list[dict[str, Any]] = Field(default_factory=list)
    retrieval_mode: str
    degraded_reason: str | None = None
    latency_ms: float
