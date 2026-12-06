"""Human-approval state machine, pre-execution revalidation, and audited GitHub MCP action execution."""

from datetime import datetime, timezone
from typing import Any
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.mcp.client import (
    GitHubMCPClient,
    MCPConnectionError,
    MCPExecutionError,
    MCPPermissionError,
    MCPToolUnavailableError,
)
from app.mcp.github_mcp_server import validate_safe_branch_name, validate_safe_repo_path
from app.models.enums import ActionLogStatus, ProposalActionType, ProposalStatus
from app.models.mcp import ContributionSession, GithubActionLog, GithubActionProposal
from app.models.repository import IndexedFile, Repository


class ProposalStateError(RuntimeError):
    """Raised when an approval, rejection, or execution violates proposal state rules."""


class UnauthorizedActionError(PermissionError):
    """Raised when attempting to execute an unapproved or rejected proposal."""


async def create_contribution_proposals(
    repo: Repository,
    session: ContributionSession,
    actions: list[ProposalActionType],
    draft_pr: bool,
    db: AsyncSession,
) -> list[GithubActionProposal]:
    """Create PENDING_APPROVAL proposals for the requested GitHub contribution actions."""
    patch = session.patch_json or {}
    files = patch.get("files") or []
    if not files:
        raise ProposalStateError("Generate and validate a code patch before proposing GitHub actions.")

    branch_name = validate_safe_branch_name(str(patch.get("branch_name") or ""), allow_protected=False)
    base_branch = repo.default_branch
    commit_msg = str(patch.get("commit_message") or f"Fix issue #{session.issue_number}")
    pr_title = str(patch.get("pr_title") or f"Fix #{session.issue_number}: {session.issue_title[:120]}")
    pr_body = str(patch.get("pr_body") or f"Addresses #{session.issue_number}.")
    citations = list((session.investigation_json or {}).get("verified_citations") or [])[:10]

    file_summary = [
        {"path": f["file_path"], "action": f["action"], "additions": f["additions"], "deletions": f["deletions"]}
        for f in files
    ]

    created: list[GithubActionProposal] = []
    for action in actions:
        if action == ProposalActionType.CREATE_BRANCH:
            title = f"Create branch '{branch_name}' from '{base_branch}'"
            payload = {
                "owner": repo.owner,
                "repo": repo.name,
                "branch": branch_name,
                "from_branch": base_branch,
            }
            rationale = f"Isolate fix for issue #{session.issue_number} onto feature branch '{branch_name}'."
        elif action == ProposalActionType.APPLY_PATCH:
            title = f"Validate & stage approved patch ({len(files)} file(s)) for '{branch_name}'"
            payload = {
                "owner": repo.owner,
                "repo": repo.name,
                "branch": branch_name,
                "base_branch": base_branch,
                "version_id": str(session.version_id) if session.version_id else None,
                "files": file_summary,
                "patch_files": [
                    {
                        "path": f["file_path"],
                        "action": f["action"],
                        "content": f["proposed_content"],
                    }
                    for f in files
                ],
            }
            rationale = "Revalidate patch diffs against the active snapshot before committing changes."
        elif action == ProposalActionType.CREATE_COMMIT:
            title = f"Commit {len(files)} patched file(s) to '{branch_name}'"
            payload = {
                "owner": repo.owner,
                "repo": repo.name,
                "branch": branch_name,
                "message": commit_msg,
                "files": [
                    {
                        "path": f["file_path"],
                        "action": f["action"],
                        "content": f["proposed_content"],
                    }
                    for f in files
                ],
                "diff_summary": file_summary,
            }
            rationale = f"Commit verified patch changes onto '{branch_name}' with message: {commit_msg}"
        elif action in {ProposalActionType.CREATE_PR, ProposalActionType.CREATE_DRAFT_PR}:
            is_draft = draft_pr or (action == ProposalActionType.CREATE_DRAFT_PR)
            title = f"Open {'Draft ' if is_draft else ''}Pull Request: {pr_title}"
            payload = {
                "owner": repo.owner,
                "repo": repo.name,
                "title": pr_title,
                "body": pr_body,
                "head": branch_name,
                "base": base_branch,
                "draft": is_draft,
                "files": file_summary,
            }
            rationale = f"Propose changes on '{branch_name}' into '{base_branch}' for human review."
        else:
            raise ProposalStateError(f"Unsupported contribution action '{action.value}'.")

        prop = GithubActionProposal(
            repository_id=repo.id,
            contribution_id=session.id,
            action_type=action,
            title=title[:500],
            payload_json=payload,
            rationale=rationale,
            citations_json=citations,
            status=ProposalStatus.PENDING_APPROVAL,
        )
        db.add(prop)
        created.append(prop)

    await db.flush()
    return created


async def approve_proposal(
    repo_id: uuid.UUID,
    proposal_id: uuid.UUID,
    db: AsyncSession,
) -> GithubActionProposal:
    """Explicitly approve a PENDING_APPROVAL proposal."""
    prop = await db.scalar(
        select(GithubActionProposal).where(
            GithubActionProposal.id == proposal_id,
            GithubActionProposal.repository_id == repo_id,
        )
    )
    if prop is None:
        raise LookupError("Proposal not found for this repository.")
    if prop.status == ProposalStatus.EXECUTED:
        raise ProposalStateError("Proposal has already been executed.")
    if prop.status == ProposalStatus.REJECTED:
        raise ProposalStateError("Rejected proposals cannot be approved; create a new proposal.")
    if prop.status == ProposalStatus.APPROVED:
        return prop

    prop.status = ProposalStatus.APPROVED
    prop.reviewed_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(prop)
    return prop


async def reject_proposal(
    repo_id: uuid.UUID,
    proposal_id: uuid.UUID,
    db: AsyncSession,
    reason: str | None = None,
) -> GithubActionProposal:
    """Explicitly reject a proposal and block execution."""
    prop = await db.scalar(
        select(GithubActionProposal).where(
            GithubActionProposal.id == proposal_id,
            GithubActionProposal.repository_id == repo_id,
        )
    )
    if prop is None:
        raise LookupError("Proposal not found for this repository.")
    if prop.status == ProposalStatus.EXECUTED:
        raise ProposalStateError("Cannot reject an already executed proposal.")

    prop.status = ProposalStatus.REJECTED
    prop.reviewed_at = datetime.now(timezone.utc)
    if reason and reason.strip():
        payload = dict(prop.payload_json or {})
        payload["rejection_reason"] = reason.strip()[:500]
        prop.payload_json = payload
    await db.commit()
    await db.refresh(prop)
    return prop


async def execute_approved_proposal(
    repo_id: uuid.UUID,
    proposal_id: uuid.UUID,
    db: AsyncSession,
    settings: Settings | None = None,
    mcp_client: GitHubMCPClient | None = None,
) -> tuple[GithubActionProposal, GithubActionLog]:
    """Revalidate repository/branch/patch state and execute one APPROVED proposal via MCP."""
    cfg = settings or get_settings()
    repo = await db.scalar(select(Repository).where(Repository.id == repo_id))
    prop = await db.scalar(
        select(GithubActionProposal).where(
            GithubActionProposal.id == proposal_id,
            GithubActionProposal.repository_id == repo_id,
        )
    )
    if repo is None or prop is None:
        raise LookupError("Repository or proposal not found.")

    # Duplicate execution guard
    if prop.status == ProposalStatus.EXECUTED:
        raise ProposalStateError("Duplicate execution blocked: proposal has already been executed.")
    prior_success = await db.scalar(
        select(GithubActionLog).where(
            GithubActionLog.proposal_id == prop.id,
            GithubActionLog.status == ActionLogStatus.SUCCESS,
        )
    )
    if prior_success is not None:
        raise ProposalStateError("Duplicate execution blocked: action log already records SUCCESS.")

    # Strict explicit approval gate
    if prop.status != ProposalStatus.APPROVED:
        raise UnauthorizedActionError(
            f"Execution denied: proposal status is '{prop.status.value}'. Explicit human approval ('APPROVED') is required."
        )

    if prop.contribution_id is not None:
        linked_session = await db.scalar(
            select(ContributionSession).where(ContributionSession.id == prop.contribution_id)
        )
        if linked_session is not None and (linked_session.patch_json or {}).get("status") == "REJECTED":
            raise ProposalStateError(
                "Execution denied: the associated code patch has been rejected. Generate a new patch and proposal."
            )

    payload = dict(prop.payload_json or {})
    # Revalidate repository identity matches registered repo
    payload_owner = str(payload.get("owner") or repo.owner)
    payload_repo = str(payload.get("repo") or repo.name)
    if (
        payload_owner.lower() != repo.owner.lower()
        or payload_repo.lower() != repo.name.lower()
    ):
        raise UnauthorizedActionError(
            "Execution denied: proposal repository identity does not match registered repository."
        )

    client = mcp_client or GitHubMCPClient(cfg)
    tool_name = "unknown"
    req_summary: dict[str, Any] = {}

    try:
        if prop.action_type == ProposalActionType.CREATE_BRANCH:
            tool_name = "create_branch"
            branch = validate_safe_branch_name(str(payload.get("branch") or ""), allow_protected=False)
            from_branch = str(payload.get("from_branch") or repo.default_branch)
            req_summary = {"owner": repo.owner, "repo": repo.name, "branch": branch, "from_branch": from_branch}
            res = await client.create_branch(
                owner=repo.owner,
                repo=repo.name,
                branch=branch,
                from_branch=from_branch,
            )
            github_url = res.get("html_url")

        elif prop.action_type == ProposalActionType.APPLY_PATCH:
            tool_name = "apply_patch_validate"
            branch = validate_safe_branch_name(str(payload.get("branch") or ""), allow_protected=False)
            patch_files = payload.get("patch_files") or []
            if not patch_files:
                raise ProposalStateError("No patch files present in APPLY_PATCH proposal.")
            paths = [validate_safe_repo_path(str(f.get("path") or "")) for f in patch_files]
            if repo.active_version_id is None:
                raise ProposalStateError("Repository has no active indexed snapshot to validate patch against.")
            existing_rows = list(
                (
                    await db.scalars(
                        select(IndexedFile).where(
                            IndexedFile.version_id == repo.active_version_id,
                            IndexedFile.file_path.in_(paths),
                        )
                    )
                ).all()
            )
            existing_set = {r.file_path for r in existing_rows}
            for item, safe_path in zip(patch_files, paths, strict=True):
                act = str(item.get("action") or "modify").lower()
                if act in {"modify", "delete"} and safe_path not in existing_set:
                    raise ProposalStateError(
                        f"Revalidation failed: '{safe_path}' no longer exists in active snapshot."
                    )
            req_summary = {"branch": branch, "files_validated": paths}
            res = {"validated": True, "branch": branch, "files": paths}
            github_url = None

        elif prop.action_type == ProposalActionType.CREATE_COMMIT:
            tool_name = "push_files"
            branch = validate_safe_branch_name(str(payload.get("branch") or ""), allow_protected=False)
            message = str(payload.get("message") or "").strip()
            patch_files = payload.get("files") or []
            for item in patch_files:
                validate_safe_repo_path(str(item.get("path") or ""))
            req_summary = {
                "owner": repo.owner,
                "repo": repo.name,
                "branch": branch,
                "message": message,
                "file_count": len(patch_files),
            }
            res = await client.push_files(
                owner=repo.owner,
                repo=repo.name,
                branch=branch,
                message=message,
                files=patch_files,
            )
            github_url = res.get("html_url")

        elif prop.action_type in {ProposalActionType.CREATE_PR, ProposalActionType.CREATE_DRAFT_PR}:
            tool_name = "create_pull_request"
            head = validate_safe_branch_name(str(payload.get("head") or ""), allow_protected=False)
            base = str(payload.get("base") or repo.default_branch)
            title = str(payload.get("title") or "").strip()
            body = str(payload.get("body") or "").strip()
            draft = bool(payload.get("draft", True))
            req_summary = {
                "owner": repo.owner,
                "repo": repo.name,
                "head": head,
                "base": base,
                "title": title,
                "draft": draft,
            }
            res = await client.create_pull_request(
                owner=repo.owner,
                repo=repo.name,
                title=title,
                body=body,
                head=head,
                base=base,
                draft=draft,
            )
            github_url = res.get("html_url")
        else:
            raise ProposalStateError(f"Execution not supported for action '{prop.action_type.value}'.")

        prop.status = ProposalStatus.EXECUTED
        log = GithubActionLog(
            proposal_id=prop.id,
            mcp_tool_name=tool_name,
            request_summary=req_summary,
            response_summary=res,
            github_url=github_url,
            status=ActionLogStatus.SUCCESS,
        )
        db.add(log)

        if prop.contribution_id is not None:
            session = await db.scalar(
                select(ContributionSession).where(ContributionSession.id == prop.contribution_id)
            )
            if session is not None:
                if prop.action_type in {ProposalActionType.CREATE_PR, ProposalActionType.CREATE_DRAFT_PR}:
                    session.status = "PR_CREATED"
                    patch_copy = dict(session.patch_json or {})
                    patch_copy["pr_url"] = github_url
                    patch_copy["pr_number"] = res.get("number")
                    session.patch_json = patch_copy
                elif prop.action_type == ProposalActionType.CREATE_COMMIT:
                    session.status = "COMMIT_PUSHED"

        await db.commit()
        await db.refresh(prop)
        await db.refresh(log)
        return prop, log

    except (
        MCPPermissionError,
        MCPConnectionError,
        MCPToolUnavailableError,
        MCPExecutionError,
        ProposalStateError,
        ValueError,
        PermissionError,
    ) as exc:
        await db.rollback()
        # Persist FAILED proposal status + immutable error audit log
        prop_reload = await db.scalar(
            select(GithubActionProposal).where(GithubActionProposal.id == proposal_id)
        )
        assert prop_reload is not None
        prop_reload.status = ProposalStatus.FAILED
        err_log = GithubActionLog(
            proposal_id=prop_reload.id,
            mcp_tool_name=tool_name,
            request_summary=req_summary,
            response_summary={},
            status=ActionLogStatus.ERROR,
            error_message=str(exc)[:800],
        )
        db.add(err_log)
        await db.commit()
        await db.refresh(prop_reload)
        await db.refresh(err_log)
        return prop_reload, err_log
