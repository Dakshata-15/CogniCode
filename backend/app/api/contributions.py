"""Phase 7 API endpoints for GitHub MCP capabilities, issue analysis, investigation, patches, tests, and approvals."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.contribution.action_executor import (
    ProposalStateError,
    UnauthorizedActionError,
    approve_proposal,
    create_contribution_proposals,
    execute_approved_proposal,
    reject_proposal,
)
from app.contribution.investigator import investigate_issue_against_repository
from app.contribution.issue_analyzer import (
    IssueReferenceError,
    analyze_github_issue,
    parse_issue_reference,
)
from app.contribution.patch_generator import (
    PatchValidationError,
    ProposedFilePatch,
    generate_patch_for_contribution,
    validate_and_build_patch_bundle,
)
from app.contribution.test_runner import (
    DisallowedTestCommandError,
    IncompatibleTestProfileError,
    check_profile_compatibility,
    detect_snapshot_build_info,
    preview_sandboxed_tests,
    run_sandboxed_tests,
)
from app.database import get_db
from app.ingestion.git_cloner import GitCloneError
from app.mcp.client import (
    GitHubMCPClient,
    MCPConnectionError,
    MCPExecutionError,
    MCPPermissionError,
    MCPToolUnavailableError,
)
from app.models.mcp import ContributionSession, GithubActionLog, GithubActionProposal
from app.models.repository import Repository
from app.rag.llm_provider import LLMConfigError
from app.schemas.contribution import (
    ActionLogResponse,
    AnalyzeIssueRequest,
    ContributionDetailResponse,
    ContributionSessionResponse,
    CreateProposalsRequest,
    ExecuteProposalResponse,
    GeneratePatchRequest,
    InvestigateRequest,
    MCPCapabilitiesResponse,
    ProposalResponse,
    RejectProposalRequest,
    RunTestsRequest,
    TestExecutionPreviewResponse,
)

router = APIRouter(tags=["contributions", "mcp"])


async def _load_repo_or_404(repo_id: uuid.UUID, db: AsyncSession) -> Repository:
    repo = await db.scalar(select(Repository).where(Repository.id == repo_id))
    if repo is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Repository not found.")
    return repo


async def _load_contribution_or_404(
    repo_id: uuid.UUID,
    contribution_id: uuid.UUID,
    db: AsyncSession,
) -> ContributionSession:
    await _load_repo_or_404(repo_id, db)
    session = await db.scalar(
        select(ContributionSession).where(
            ContributionSession.id == contribution_id,
            ContributionSession.repository_id == repo_id,
        )
    )
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Contribution session not found for this repository.",
        )
    return session


async def _build_detail_response(
    session: ContributionSession,
    db: AsyncSession,
) -> ContributionDetailResponse:
    proposals = list(
        (
            await db.scalars(
                select(GithubActionProposal)
                .where(GithubActionProposal.contribution_id == session.id)
                .order_by(GithubActionProposal.created_at.asc())
            )
        ).all()
    )
    proposal_ids = [p.id for p in proposals]
    logs_by_proposal: dict[uuid.UUID, list[ActionLogResponse]] = {}
    if proposal_ids:
        logs = list(
            (
                await db.scalars(
                    select(GithubActionLog)
                    .where(GithubActionLog.proposal_id.in_(proposal_ids))
                    .order_by(GithubActionLog.executed_at.asc())
                )
            ).all()
        )
        for lg in logs:
            logs_by_proposal.setdefault(lg.proposal_id, []).append(
                ActionLogResponse.model_validate(lg)
            )

    prop_schemas = []
    for p in proposals:
        ps = ProposalResponse.model_validate(p)
        ps.logs = logs_by_proposal.get(p.id, [])
        prop_schemas.append(ps)

    return ContributionDetailResponse(
        contribution=ContributionSessionResponse.model_validate(session),
        proposals=prop_schemas,
    )


@router.get("/mcp/capabilities", response_model=MCPCapabilitiesResponse)
async def get_mcp_capabilities() -> MCPCapabilitiesResponse:
    """Discover configured GitHub MCP server status and allowlisted workflow tools."""
    client = GitHubMCPClient(get_settings())
    cap = await client.discover_capabilities()
    return MCPCapabilitiesResponse(
        connected=cap.connected,
        mode=cap.mode,
        server_name=cap.server_name,
        available_tools=cap.available_tools,
        supported_workflow_tools=cap.supported_workflow_tools,
        missing_tools=cap.missing_tools,
        write_enabled=cap.write_enabled,
        error=cap.error,
    )


@router.get(
    "/repositories/{repo_id}/contributions",
    response_model=list[ContributionSessionResponse],
)
async def list_contributions(
    repo_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> list[ContributionSessionResponse]:
    """List saved issue investigation and contribution sessions for a repository."""
    await _load_repo_or_404(repo_id, db)
    rows = list(
        (
            await db.scalars(
                select(ContributionSession)
                .where(ContributionSession.repository_id == repo_id)
                .order_by(ContributionSession.updated_at.desc())
            )
        ).all()
    )
    return [ContributionSessionResponse.model_validate(r) for r in rows]


@router.post(
    "/repositories/{repo_id}/contributions/analyze-issue",
    response_model=ContributionDetailResponse,
    status_code=status.HTTP_201_CREATED,
)
async def analyze_issue_endpoint(
    repo_id: uuid.UUID,
    payload: AnalyzeIssueRequest,
    db: AsyncSession = Depends(get_db),
) -> ContributionDetailResponse:
    """Fetch a GitHub issue via MCP and produce a structured, untrusted-input-isolated triage analysis."""
    repo = await _load_repo_or_404(repo_id, db)
    settings = get_settings()

    try:
        issue_number = parse_issue_reference(
            payload.issue_ref,
            expected_owner=repo.owner,
            expected_repo=repo.name,
            allowed_hosts=tuple(settings.allowed_github_hosts),
        )
    except IssueReferenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc

    mcp_client = GitHubMCPClient(settings)
    try:
        issue_data = await mcp_client.get_issue_with_comments(
            owner=repo.owner,
            repo=repo.name,
            issue_number=issue_number,
        )
    except MCPPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except MCPConnectionError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except MCPToolUnavailableError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    except MCPExecutionError as exc:
        msg = str(exc)
        lower = msg.lower()
        if "not found" in lower:
            code = status.HTTP_404_NOT_FOUND
        elif "is a pull request, not an issue" in lower:
            code = status.HTTP_422_UNPROCESSABLE_CONTENT
        else:
            code = status.HTTP_502_BAD_GATEWAY
        raise HTTPException(status_code=code, detail=msg) from exc

    analysis = await analyze_github_issue(
        issue_data=issue_data,
        repo_slug=f"{repo.owner}/{repo.name}",
        settings=settings,
    )

    session = ContributionSession(
        repository_id=repo.id,
        version_id=repo.active_version_id,
        issue_number=issue_number,
        issue_url=str(
            issue_data.get("html_url")
            or f"https://github.com/{repo.owner}/{repo.name}/issues/{issue_number}"
        ),
        issue_title=str(issue_data.get("title") or f"Issue #{issue_number}")[:500],
        issue_data_json=issue_data,
        issue_analysis_json=analysis,
        status="ISSUE_ANALYZED",
    )
    db.add(session)
    await db.commit()
    await db.refresh(session)
    return await _build_detail_response(session, db)


@router.get(
    "/repositories/{repo_id}/contributions/{contribution_id}",
    response_model=ContributionDetailResponse,
)
async def get_contribution_detail(
    repo_id: uuid.UUID,
    contribution_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> ContributionDetailResponse:
    """Return full contribution state including proposals and audit logs."""
    session = await _load_contribution_or_404(repo_id, contribution_id, db)
    return await _build_detail_response(session, db)


@router.post(
    "/repositories/{repo_id}/contributions/{contribution_id}/investigate",
    response_model=ContributionDetailResponse,
)
async def investigate_contribution_endpoint(
    repo_id: uuid.UUID,
    contribution_id: uuid.UUID,
    payload: InvestigateRequest | None = None,
    db: AsyncSession = Depends(get_db),
) -> ContributionDetailResponse:
    """Run hybrid retrieval, impact analysis, citation verification, and solution recommendation."""
    repo = await _load_repo_or_404(repo_id, db)
    session = await _load_contribution_or_404(repo_id, contribution_id, db)

    try:
        res = await investigate_issue_against_repository(
            repo=repo,
            issue_data=session.issue_data_json,
            issue_analysis=session.issue_analysis_json,
            db=db,
            top_k=payload.top_k if payload else 10,
            settings=get_settings(),
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc

    session.version_id = uuid.UUID(res["version_id"])
    session.investigation_json = {
        **res["investigation"],
        "retrieval_mode": res["retrieval_mode"],
        "degraded_reason": res["degraded_reason"],
    }
    session.solution_json = res["solution"]
    session.test_results_json = {
        **(session.test_results_json or {}),
        "recommended_existing_tests": res["solution"].get("recommended_existing_tests", []),
        "recommended_new_tests": res["solution"].get("recommended_new_tests", []),
    }
    session.status = "INVESTIGATED"
    await db.commit()
    await db.refresh(session)
    return await _build_detail_response(session, db)


@router.post(
    "/repositories/{repo_id}/contributions/{contribution_id}/patch",
    response_model=ContributionDetailResponse,
)
async def generate_patch_endpoint(
    repo_id: uuid.UUID,
    contribution_id: uuid.UUID,
    payload: GeneratePatchRequest | None = None,
    db: AsyncSession = Depends(get_db),
) -> ContributionDetailResponse:
    """Generate or validate file-by-file proposed code diffs without modifying workspace files."""
    repo = await _load_repo_or_404(repo_id, db)
    session = await _load_contribution_or_404(repo_id, contribution_id, db)
    settings = get_settings()

    try:
        if payload and payload.manual_files:
            patch_bundle = await validate_and_build_patch_bundle(
                repo=repo,
                issue_number=session.issue_number,
                issue_title=session.issue_title,
                raw_files=[
                    ProposedFilePatch(
                        file_path=f.file_path,
                        action=f.action,
                        proposed_content=f.proposed_content,
                        rationale=f.rationale,
                    )
                    for f in payload.manual_files
                ],
                summary=payload.summary or f"Proposed patch for issue #{session.issue_number}",
                branch_name=payload.branch_name or "",
                commit_message=payload.commit_message or f"fix: address issue #{session.issue_number}",
                pr_title=payload.pr_title or f"Fix #{session.issue_number}: {session.issue_title[:120]}",
                pr_body=payload.pr_body or f"Addresses #{session.issue_number}.",
                db=db,
                settings=settings,
            )
        else:
            patch_bundle = await generate_patch_for_contribution(
                repo=repo,
                issue_data=session.issue_data_json,
                solution_json=session.solution_json,
                investigation_json=session.investigation_json,
                db=db,
                instructions=payload.instructions if payload else None,
                settings=settings,
            )
    except (PatchValidationError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    except LLMConfigError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc

    session.patch_json = patch_bundle
    session.status = "PATCH_GENERATED"
    await db.commit()
    await db.refresh(session)
    return await _build_detail_response(session, db)


@router.post(
    "/repositories/{repo_id}/contributions/{contribution_id}/patch/reject",
    response_model=ContributionDetailResponse,
)
async def reject_patch_endpoint(
    repo_id: uuid.UUID,
    contribution_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> ContributionDetailResponse:
    """Reject the currently generated code patch proposal."""
    session = await _load_contribution_or_404(repo_id, contribution_id, db)
    patch = dict(session.patch_json or {})
    if not patch:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No patch to reject.")
    patch["status"] = "REJECTED"
    session.patch_json = patch
    session.status = "PATCH_REJECTED"
    await db.commit()
    await db.refresh(session)
    return await _build_detail_response(session, db)


@router.get(
    "/repositories/{repo_id}/tests/preview",
    response_model=TestExecutionPreviewResponse,
)
async def preview_tests_endpoint(
    repo_id: uuid.UUID,
    runner_profile: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
) -> TestExecutionPreviewResponse:
    """Detect repository build system and preview the exact allowlisted test command before execution."""
    repo = await _load_repo_or_404(repo_id, db)
    try:
        preview = await preview_sandboxed_tests(
            repo=repo,
            db=db,
            runner_profile=runner_profile,
        )
    except (DisallowedTestCommandError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    return TestExecutionPreviewResponse.model_validate(preview)


@router.post(
    "/repositories/{repo_id}/contributions/{contribution_id}/tests/run",
    response_model=ContributionDetailResponse,
)
async def run_tests_endpoint(
    repo_id: uuid.UUID,
    contribution_id: uuid.UUID,
    payload: RunTestsRequest,
    db: AsyncSession = Depends(get_db),
) -> ContributionDetailResponse:
    """Run an allowlisted test profile inside an isolated disposable clone with optional patch applied."""
    repo = await _load_repo_or_404(repo_id, db)
    session = await _load_contribution_or_404(repo_id, contribution_id, db)

    # Fast-fail if snapshot build files do not match the selected test profile
    try:
        detection = await detect_snapshot_build_info(repo, db)
        compatible, incompat_reason = check_profile_compatibility(
            payload.runner_profile, detection
        )
        if not compatible:
            raise IncompatibleTestProfileError(
                incompat_reason or f"Incompatible test profile '{payload.runner_profile}'."
            )
    except (DisallowedTestCommandError, IncompatibleTestProfileError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc

    patch_files = (
        (session.patch_json or {}).get("files") if payload.apply_patch else None
    )
    try:
        run_res = await run_sandboxed_tests(
            repo=repo,
            runner_profile=payload.runner_profile,
            patch_files=patch_files,
            target_test_paths=payload.target_test_paths,
            settings=get_settings(),
        )
    except (DisallowedTestCommandError, IncompatibleTestProfileError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    except GitCloneError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    tr = dict(session.test_results_json or {})
    runs = list(tr.get("execution_runs") or [])
    runs.insert(0, run_res)
    tr["execution_runs"] = runs[:15]
    session.test_results_json = tr
    session.status = "TESTED"
    await db.commit()
    await db.refresh(session)
    return await _build_detail_response(session, db)


@router.post(
    "/repositories/{repo_id}/contributions/{contribution_id}/proposals",
    response_model=ContributionDetailResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_proposals_endpoint(
    repo_id: uuid.UUID,
    contribution_id: uuid.UUID,
    payload: CreateProposalsRequest | None = None,
    db: AsyncSession = Depends(get_db),
) -> ContributionDetailResponse:
    """Create PENDING_APPROVAL GitHub action proposals for explicit human review."""
    repo = await _load_repo_or_404(repo_id, db)
    session = await _load_contribution_or_404(repo_id, contribution_id, db)
    req = payload or CreateProposalsRequest()

    try:
        await create_contribution_proposals(
            repo=repo,
            session=session,
            actions=req.actions,
            draft_pr=req.draft_pr,
            db=db,
        )
    except (ProposalStateError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc

    await db.commit()
    await db.refresh(session)
    return await _build_detail_response(session, db)


@router.post(
    "/repositories/{repo_id}/proposals/{proposal_id}/approve",
    response_model=ProposalResponse,
)
async def approve_proposal_endpoint(
    repo_id: uuid.UUID,
    proposal_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> ProposalResponse:
    """Explicitly approve a proposed GitHub action."""
    try:
        prop = await approve_proposal(repo_id=repo_id, proposal_id=proposal_id, db=db)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ProposalStateError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return ProposalResponse.model_validate(prop)


@router.post(
    "/repositories/{repo_id}/proposals/{proposal_id}/reject",
    response_model=ProposalResponse,
)
async def reject_proposal_endpoint(
    repo_id: uuid.UUID,
    proposal_id: uuid.UUID,
    payload: RejectProposalRequest | None = None,
    db: AsyncSession = Depends(get_db),
) -> ProposalResponse:
    """Explicitly reject a proposed GitHub action."""
    try:
        prop = await reject_proposal(
            repo_id=repo_id,
            proposal_id=proposal_id,
            db=db,
            reason=payload.reason if payload else None,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ProposalStateError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return ProposalResponse.model_validate(prop)


@router.post(
    "/repositories/{repo_id}/proposals/{proposal_id}/execute",
    response_model=ExecuteProposalResponse,
)
async def execute_proposal_endpoint(
    repo_id: uuid.UUID,
    proposal_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> ExecuteProposalResponse:
    """Execute one explicitly APPROVED GitHub action proposal via MCP and record an immutable audit log."""
    try:
        prop, log = await execute_approved_proposal(
            repo_id=repo_id,
            proposal_id=proposal_id,
            db=db,
            settings=get_settings(),
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except UnauthorizedActionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ProposalStateError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    prop_schema = ProposalResponse.model_validate(prop)
    log_schema = ActionLogResponse.model_validate(log)
    prop_schema.logs = [log_schema]
    return ExecuteProposalResponse(proposal=prop_schema, log=log_schema)


@router.get(
    "/repositories/{repo_id}/actions/logs",
    response_model=list[ActionLogResponse],
)
async def list_action_logs(
    repo_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> list[ActionLogResponse]:
    """Return immutable GitHub MCP action audit logs scoped to a repository."""
    await _load_repo_or_404(repo_id, db)
    rows = list(
        (
            await db.scalars(
                select(GithubActionLog)
                .join(GithubActionProposal, GithubActionLog.proposal_id == GithubActionProposal.id)
                .where(GithubActionProposal.repository_id == repo_id)
                .order_by(GithubActionLog.executed_at.desc())
            )
        ).all()
    )
    return [ActionLogResponse.model_validate(r) for r in rows]
