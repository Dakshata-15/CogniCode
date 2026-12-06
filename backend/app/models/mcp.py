"""MCP GitHub contribution workspace, human-approval proposal, and execution audit log models."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Enum, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base
from app.models.enums import ActionLogStatus, ProposalActionType, ProposalStatus


class ContributionSession(Base):
    """Repository- and version-isolated GitHub issue investigation and contribution workspace."""

    __tablename__ = "contribution_sessions"
    __table_args__ = (
        Index("idx_contrib_sessions_repo_created", "repository_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    repository_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False
    )
    version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("repository_versions.id", ondelete="SET NULL"), nullable=True
    )
    issue_number: Mapped[int] = mapped_column(Integer, nullable=False)
    issue_url: Mapped[str] = mapped_column(Text, nullable=False)
    issue_title: Mapped[str] = mapped_column(String(500), nullable=False)
    issue_data_json: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    issue_analysis_json: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    investigation_json: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    solution_json: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    patch_json: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    test_results_json: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(64), default="ISSUE_ANALYZED", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class GithubActionProposal(Base):
    """Proposed external GitHub operation awaiting explicit human approval."""

    __tablename__ = "github_action_proposals"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    repository_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False
    )
    contribution_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("contribution_sessions.id", ondelete="CASCADE"), nullable=True
    )
    action_type: Mapped[ProposalActionType] = mapped_column(
        Enum(ProposalActionType, name="proposal_action_type_enum"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    citations_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, nullable=False)
    status: Mapped[ProposalStatus] = mapped_column(
        Enum(ProposalStatus, name="proposal_status_enum"),
        default=ProposalStatus.PENDING_APPROVAL,
        nullable=False,
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class GithubActionLog(Base):
    """Immutable audit log of executed MCP GitHub tool calls."""

    __tablename__ = "github_action_logs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    proposal_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("github_action_proposals.id", ondelete="CASCADE"),
        nullable=False,
    )
    mcp_tool_name: Mapped[str] = mapped_column(String(128), nullable=False)
    request_summary: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    response_summary: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    github_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[ActionLogStatus] = mapped_column(
        Enum(ActionLogStatus, name="action_log_status_enum"), nullable=False
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    executed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
