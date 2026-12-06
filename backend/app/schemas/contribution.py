"""Pydantic schemas for Phase 7 MCP capabilities, issue investigation, patch diffs, tests, and action approvals."""

from datetime import datetime
from typing import Any, Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import ActionLogStatus, ProposalActionType, ProposalStatus


class MCPCapabilitiesResponse(BaseModel):
    connected: bool
    mode: str
    server_name: str | None = None
    available_tools: list[str] = Field(default_factory=list)
    supported_workflow_tools: list[str] = Field(default_factory=list)
    missing_tools: list[str] = Field(default_factory=list)
    write_enabled: bool = False
    error: str | None = None


class AnalyzeIssueRequest(BaseModel):
    issue_ref: str = Field(..., min_length=1, max_length=500, examples=["https://github.com/spring-projects/spring-petclinic/issues/1"])


class InvestigateRequest(BaseModel):
    top_k: int = Field(default=10, ge=1, le=20)


class ManualPatchFileInput(BaseModel):
    file_path: str = Field(..., min_length=1, max_length=500)
    action: Literal["modify", "create", "delete"] = "modify"
    proposed_content: str = ""
    rationale: str = ""


class GeneratePatchRequest(BaseModel):
    instructions: str | None = Field(default=None, max_length=1000)
    manual_files: list[ManualPatchFileInput] | None = None
    summary: str | None = Field(default=None, max_length=500)
    branch_name: str | None = Field(default=None, max_length=120)
    commit_message: str | None = Field(default=None, max_length=300)
    pr_title: str | None = Field(default=None, max_length=250)
    pr_body: str | None = Field(default=None, max_length=4000)


class RunTestsRequest(BaseModel):
    runner_profile: str = Field(..., min_length=1, max_length=64)
    target_test_paths: list[str] = Field(default_factory=list)
    apply_patch: bool = True


class TestProfileOptionSchema(BaseModel):
    profile: str
    label: str
    supports_paths: bool
    compatible: bool
    reason: str | None = None
    planned_command: str


class TestExecutionPreviewResponse(BaseModel):
    repository_id: str
    detected_project_type: str
    detected_systems: list[str] = Field(default_factory=list)
    recommended_profile: str
    selected_profile: str
    compatible: bool
    incompatibility_reason: str | None = None
    planned_command: str
    working_directory: str
    available_profiles: list[TestProfileOptionSchema] = Field(default_factory=list)


class CreateProposalsRequest(BaseModel):
    actions: list[ProposalActionType] = Field(
        default_factory=lambda: [
            ProposalActionType.CREATE_BRANCH,
            ProposalActionType.APPLY_PATCH,
            ProposalActionType.CREATE_COMMIT,
            ProposalActionType.CREATE_PR,
        ]
    )
    draft_pr: bool = True


class RejectProposalRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class ActionLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    proposal_id: uuid.UUID
    mcp_tool_name: str
    request_summary: dict[str, Any] = Field(default_factory=dict)
    response_summary: dict[str, Any] = Field(default_factory=dict)
    github_url: str | None = None
    status: ActionLogStatus
    error_message: str | None = None
    executed_at: datetime


class ProposalResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    repository_id: uuid.UUID
    contribution_id: uuid.UUID | None = None
    action_type: ProposalActionType
    title: str
    payload_json: dict[str, Any] = Field(default_factory=dict)
    rationale: str
    citations_json: list[dict[str, Any]] = Field(default_factory=list)
    status: ProposalStatus
    reviewed_at: datetime | None = None
    created_at: datetime
    logs: list[ActionLogResponse] = Field(default_factory=list)


class ExecuteProposalResponse(BaseModel):
    proposal: ProposalResponse
    log: ActionLogResponse


class ContributionSessionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    repository_id: uuid.UUID
    version_id: uuid.UUID | None = None
    issue_number: int
    issue_url: str
    issue_title: str
    issue_data_json: dict[str, Any] = Field(default_factory=dict)
    issue_analysis_json: dict[str, Any] = Field(default_factory=dict)
    investigation_json: dict[str, Any] = Field(default_factory=dict)
    solution_json: dict[str, Any] = Field(default_factory=dict)
    patch_json: dict[str, Any] = Field(default_factory=dict)
    test_results_json: dict[str, Any] = Field(default_factory=dict)
    status: str
    created_at: datetime
    updated_at: datetime


class ContributionDetailResponse(BaseModel):
    contribution: ContributionSessionResponse
    proposals: list[ProposalResponse] = Field(default_factory=list)
