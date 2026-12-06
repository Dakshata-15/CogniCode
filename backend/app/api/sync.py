"""Phase 6 API endpoints for repository update tracking, incremental sync, commit diffs, and GitHub webhooks."""

import json
import logging
import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.repositories import _to_repository_response
from app.config import get_settings
from app.database import get_db
from app.ingestion.github_client import (
    GitHubApiError,
    GitHubMetadataError,
    GitHubRateLimitError,
    compare_commits,
    fetch_latest_commit,
)
from app.models.enums import SyncStatus, SyncTriggerType, VersionStatus
from app.models.repository import Repository, RepositoryVersion
from app.models.sync import RepositorySyncEvent
from app.schemas.repository import RepositoryVersionResponse
from app.schemas.sync import (
    CommitCompareResponse,
    CommitInfoSchema,
    RenamedFileSchema,
    RepositoryActivityResponse,
    SyncEventResponse,
    SyncStatusResponse,
    SyncTriggerRequest,
    SyncTriggerResponse,
    UpdateCheckResponse,
    WebhookAckResponse,
)
from app.sync.service import check_repository_updates, schedule_incremental_sync
from app.sync.webhook import (
    WebhookPayloadError,
    parse_github_push_payload,
    verify_github_webhook_signature,
)

logger = logging.getLogger(__name__)
router = APIRouter(tags=["sync", "webhooks"])

_ACTIVE_SYNC_STATUSES = {SyncStatus.PENDING, SyncStatus.IN_PROGRESS}
_ACTIVE_VERSION_STATUSES = {
    VersionStatus.QUEUED,
    VersionStatus.CLONING,
    VersionStatus.DISCOVERING_FILES,
    VersionStatus.PARSING,
    VersionStatus.INDEXING,
    VersionStatus.EMBEDDING,
}


async def _load_repo_or_404(repo_id: uuid.UUID, db: AsyncSession) -> Repository:
    repo = await db.scalar(
        select(Repository)
        .options(selectinload(Repository.versions))
        .where(Repository.id == repo_id)
    )
    if repo is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Repository not found.")
    return repo


def _active_indexed_sha(repo: Repository) -> str | None:
    if repo.active_version_id is not None:
        for v in repo.versions:
            if v.id == repo.active_version_id:
                return v.commit_sha
    for v in repo.versions:
        if v.status in {VersionStatus.COMPLETED, VersionStatus.READY}:
            return v.commit_sha
    return None


@router.get("/repositories/{repo_id}/activity", response_model=RepositoryActivityResponse)
async def get_repository_activity(
    repo_id: uuid.UUID,
    limit: int = Query(default=25, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
) -> RepositoryActivityResponse:
    """Return latest commit tracking overview, sync history, and version snapshots."""
    repo = await _load_repo_or_404(repo_id, db)
    events = list(
        (
            await db.scalars(
                select(RepositorySyncEvent)
                .where(RepositorySyncEvent.repository_id == repo.id)
                .order_by(RepositorySyncEvent.created_at.desc())
                .limit(limit)
            )
        ).all()
    )

    indexed_sha = _active_indexed_sha(repo)
    latest_event = events[0] if events else None
    current_sync = next((e for e in events if e.status in _ACTIVE_SYNC_STATUSES), None)

    last_successful_at = next(
        (e.completed_at or e.created_at for e in events if e.status == SyncStatus.COMPLETED),
        None,
    )
    if last_successful_at is None:
        for v in repo.versions:
            if v.id == repo.active_version_id and v.indexed_at is not None:
                last_successful_at = v.indexed_at
                break

    has_pending = bool(
        repo.remote_head_sha and indexed_sha and repo.remote_head_sha != indexed_sha
    )

    return RepositoryActivityResponse(
        repository=_to_repository_response(repo),
        indexed_commit_sha=indexed_sha,
        remote_head_sha=repo.remote_head_sha,
        remote_checked_at=repo.remote_checked_at,
        has_pending_update=has_pending,
        last_successful_sync_at=last_successful_at,
        current_sync=SyncEventResponse.model_validate(current_sync) if current_sync else None,
        latest_sync_event=SyncEventResponse.model_validate(latest_event) if latest_event else None,
        sync_history=[SyncEventResponse.model_validate(e) for e in events],
        versions=[RepositoryVersionResponse.model_validate(v) for v in repo.versions[:limit]],
    )


@router.post("/repositories/{repo_id}/sync/check", response_model=UpdateCheckResponse)
async def check_updates_endpoint(
    repo_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> UpdateCheckResponse:
    """Check GitHub for newer commits on the tracked default branch and preview changed files."""
    repo = await _load_repo_or_404(repo_id, db)
    settings = get_settings()
    try:
        res = await check_repository_updates(repo=repo, db=db, settings=settings)
    except GitHubRateLimitError as exc:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc)) from exc
    except GitHubMetadataError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except GitHubApiError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    return UpdateCheckResponse(
        repository_id=res.repository_id,
        branch=res.branch,
        indexed_commit_sha=res.indexed_commit_sha,
        remote_commit_sha=res.remote_commit_sha,
        has_updates=res.has_updates,
        checked_at=res.checked_at,
        remote_commit=CommitInfoSchema(
            sha=res.remote_commit.sha,
            message=res.remote_commit.message,
            author=res.remote_commit.author,
            committed_at=res.remote_commit.committed_at,
            html_url=res.remote_commit.html_url,
        ),
        added_files=res.added_files,
        modified_files=res.modified_files,
        deleted_files=res.deleted_files,
        renamed_files=[RenamedFileSchema(**r) for r in res.renamed_files],
        commits=[
            CommitInfoSchema(
                sha=c.sha,
                message=c.message,
                author=c.author,
                committed_at=c.committed_at,
                html_url=c.html_url,
            )
            for c in res.commits
        ],
        total_commits_ahead=res.total_commits_ahead,
        compare_note=res.compare_note,
    )


@router.post("/repositories/{repo_id}/sync", response_model=SyncTriggerResponse, status_code=status.HTTP_202_ACCEPTED)
async def trigger_manual_sync(
    repo_id: uuid.UUID,
    response: Response,
    payload: SyncTriggerRequest | None = None,
    db: AsyncSession = Depends(get_db),
) -> SyncTriggerResponse:
    """Check for updates and queue background incremental synchronization."""
    repo = await _load_repo_or_404(repo_id, db)
    force = bool(payload.force) if payload else False

    active_event = await db.scalar(
        select(RepositorySyncEvent)
        .where(
            RepositorySyncEvent.repository_id == repo.id,
            RepositorySyncEvent.status.in_(_ACTIVE_SYNC_STATUSES),
        )
        .order_by(RepositorySyncEvent.created_at.desc())
    )
    if active_event is not None:
        return SyncTriggerResponse(
            status="in_progress",
            message="A synchronization job is already in progress for this repository.",
            sync_event=SyncEventResponse.model_validate(active_event),
            indexed_commit_sha=_active_indexed_sha(repo),
            remote_commit_sha=repo.remote_head_sha,
        )

    latest_ver = repo.versions[0] if repo.versions else None
    if latest_ver is not None and latest_ver.status in _ACTIVE_VERSION_STATUSES:
        return SyncTriggerResponse(
            status="in_progress",
            message="Initial ingestion is still running for this repository.",
            indexed_commit_sha=_active_indexed_sha(repo),
            remote_commit_sha=repo.remote_head_sha,
        )

    indexed_sha = _active_indexed_sha(repo)
    settings = get_settings()
    remote_sha = repo.remote_head_sha
    commit_msg: str | None = None
    commit_author: str | None = None

    if not force:
        try:
            remote_commit = await fetch_latest_commit(
                owner=repo.owner,
                name=repo.name,
                branch=repo.default_branch,
                settings=settings,
            )
            remote_sha = remote_commit.sha
            commit_msg = remote_commit.message
            commit_author = remote_commit.author
            repo.remote_head_sha = remote_sha
            from datetime import datetime, timezone

            repo.remote_checked_at = datetime.now(timezone.utc)
        except GitHubRateLimitError as exc:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc)
            ) from exc
        except GitHubMetadataError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except GitHubApiError as exc:
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

        if indexed_sha and remote_sha and indexed_sha == remote_sha:
            await db.commit()
            response.status_code = status.HTTP_200_OK
            return SyncTriggerResponse(
                status="up_to_date",
                message=f"Repository is already up to date at commit {indexed_sha[:8]}.",
                indexed_commit_sha=indexed_sha,
                remote_commit_sha=remote_sha,
            )

    sync_event = RepositorySyncEvent(
        repository_id=repo.id,
        trigger_type=SyncTriggerType.MANUAL,
        from_commit_sha=indexed_sha,
        to_commit_sha=remote_sha,
        commit_message=commit_msg,
        commit_author=commit_author,
        status=SyncStatus.PENDING,
        progress_pct=5,
    )
    db.add(sync_event)
    await db.commit()
    await db.refresh(sync_event)

    schedule_incremental_sync(repository_id=repo.id, sync_event_id=sync_event.id, force=force)
    return SyncTriggerResponse(
        status="queued",
        message="Incremental repository synchronization queued.",
        sync_event=SyncEventResponse.model_validate(sync_event),
        indexed_commit_sha=indexed_sha,
        remote_commit_sha=remote_sha,
    )


@router.get("/repositories/{repo_id}/sync/status", response_model=SyncStatusResponse)
async def get_sync_status(
    repo_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> SyncStatusResponse:
    """Return current synchronization progress, active snapshot, and latest sync event."""
    repo = await _load_repo_or_404(repo_id, db)
    latest_event = await db.scalar(
        select(RepositorySyncEvent)
        .where(RepositorySyncEvent.repository_id == repo.id)
        .order_by(RepositorySyncEvent.created_at.desc())
        .limit(1)
    )
    latest_ver = repo.versions[0] if repo.versions else None
    is_syncing = bool(
        (latest_event is not None and latest_event.status in _ACTIVE_SYNC_STATUSES)
        or (latest_ver is not None and latest_ver.status in _ACTIVE_VERSION_STATUSES)
    )
    return SyncStatusResponse(
        repository_id=repo.id,
        is_syncing=is_syncing,
        active_version_id=repo.active_version_id,
        indexed_commit_sha=_active_indexed_sha(repo),
        remote_head_sha=repo.remote_head_sha,
        remote_checked_at=repo.remote_checked_at,
        latest_sync_event=SyncEventResponse.model_validate(latest_event) if latest_event else None,
        latest_version=RepositoryVersionResponse.model_validate(latest_ver) if latest_ver else None,
    )


@router.get("/repositories/{repo_id}/sync/history", response_model=list[SyncEventResponse])
async def list_sync_history(
    repo_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
) -> list[SyncEventResponse]:
    """Return ordered synchronization event history for the specified repository."""
    await _load_repo_or_404(repo_id, db)
    events = (
        await db.scalars(
            select(RepositorySyncEvent)
            .where(RepositorySyncEvent.repository_id == repo_id)
            .order_by(RepositorySyncEvent.created_at.desc())
            .limit(limit)
        )
    ).all()
    return [SyncEventResponse.model_validate(e) for e in events]


@router.get("/repositories/{repo_id}/sync/events/{sync_event_id}", response_model=SyncEventResponse)
async def get_sync_event_detail(
    repo_id: uuid.UUID,
    sync_event_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> SyncEventResponse:
    """Return full file-level delta and statistics for one synchronization event."""
    await _load_repo_or_404(repo_id, db)
    event = await db.scalar(
        select(RepositorySyncEvent).where(
            RepositorySyncEvent.id == sync_event_id,
            RepositorySyncEvent.repository_id == repo_id,
        )
    )
    if event is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sync event not found.")
    return SyncEventResponse.model_validate(event)


@router.get("/repositories/{repo_id}/commits/compare", response_model=CommitCompareResponse)
async def compare_repository_commits(
    repo_id: uuid.UUID,
    base: str | None = Query(default=None, min_length=4, max_length=64),
    head: str | None = Query(default=None, min_length=1, max_length=255),
    db: AsyncSession = Depends(get_db),
) -> CommitCompareResponse:
    """Compare two commits via GitHub REST API (defaults to indexed SHA vs remote HEAD/default branch)."""
    repo = await _load_repo_or_404(repo_id, db)
    base_sha = base or _active_indexed_sha(repo)
    head_ref = head or repo.remote_head_sha or repo.default_branch
    if not base_sha:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No indexed commit SHA exists yet to compare against.",
        )

    settings = get_settings()
    try:
        diff = await compare_commits(
            owner=repo.owner,
            name=repo.name,
            base_sha=base_sha,
            head_sha=head_ref,
            settings=settings,
        )
    except GitHubRateLimitError as exc:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc)) from exc
    except GitHubMetadataError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except GitHubApiError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    return CommitCompareResponse(
        repository_id=repo.id,
        base_sha=diff.base_sha,
        head_sha=diff.head_sha,
        status=diff.status,
        ahead_by=diff.ahead_by,
        behind_by=diff.behind_by,
        total_commits=diff.total_commits,
        added_files=diff.added_files,
        modified_files=diff.modified_files,
        deleted_files=diff.deleted_files,
        renamed_files=[
            RenamedFileSchema(old_path=r.old_path, new_path=r.new_path)
            for r in diff.renamed_files
        ],
        commits=[
            CommitInfoSchema(
                sha=c.sha,
                message=c.message,
                author=c.author,
                committed_at=c.committed_at,
                html_url=c.html_url,
            )
            for c in diff.commits
        ],
    )


@router.post("/webhooks/github", response_model=WebhookAckResponse, status_code=status.HTTP_202_ACCEPTED)
async def receive_github_webhook(
    request: Request,
    response: Response,
    x_hub_signature_256: str | None = Header(default=None, alias="X-Hub-Signature-256"),
    x_github_event: str | None = Header(default=None, alias="X-GitHub-Event"),
    x_github_delivery: str | None = Header(default=None, alias="X-GitHub-Delivery"),
    db: AsyncSession = Depends(get_db),
) -> WebhookAckResponse:
    """Securely receive GitHub push webhooks using HMAC SHA-256 verification and delivery deduplication."""
    settings = get_settings()
    if not settings.webhook_secret_configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="GitHub webhook verification is disabled because GITHUB_WEBHOOK_SECRET is not configured.",
        )

    raw_body = await request.body()
    if not verify_github_webhook_signature(raw_body, x_hub_signature_256, settings.github_webhook_secret):
        logger.warning(
            "Rejected GitHub webhook with invalid or missing signature (event=%s, delivery=%s).",
            x_github_event,
            x_github_delivery,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing GitHub webhook signature.",
        )

    event_name = (x_github_event or "").strip().lower()
    delivery_id = x_github_delivery.strip() if x_github_delivery and x_github_delivery.strip() else None

    if event_name == "ping":
        response.status_code = status.HTTP_200_OK
        return WebhookAckResponse(
            status="pong",
            message="GitHub webhook signature verified.",
            event="ping",
            delivery_id=delivery_id,
        )

    if event_name != "push":
        response.status_code = status.HTTP_200_OK
        return WebhookAckResponse(
            status="ignored",
            message=f"Unsupported GitHub event '{event_name or 'unknown'}'; only 'push' events trigger synchronization.",
            event=event_name or "unknown",
            delivery_id=delivery_id,
        )

    if delivery_id is not None:
        existing_delivery = await db.scalar(
            select(RepositorySyncEvent).where(RepositorySyncEvent.delivery_id == delivery_id)
        )
        if existing_delivery is not None:
            response.status_code = status.HTTP_200_OK
            return WebhookAckResponse(
                status="duplicate",
                message="Duplicate webhook delivery ignored.",
                event="push",
                delivery_id=delivery_id,
                repository_id=existing_delivery.repository_id,
                sync_event_id=existing_delivery.id,
            )

    try:
        payload = json.loads(raw_body.decode("utf-8"))
        if not isinstance(payload, dict):
            raise WebhookPayloadError("Webhook JSON payload must be an object.")
        parsed = parse_github_push_payload(payload)
    except (UnicodeDecodeError, json.JSONDecodeError, WebhookPayloadError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Invalid GitHub push webhook payload: {exc}",
        ) from exc

    repo = await db.scalar(
        select(Repository)
        .options(selectinload(Repository.versions))
        .where(
            func.lower(Repository.owner) == parsed.owner.lower(),
            func.lower(Repository.name) == parsed.name.lower(),
        )
    )
    if repo is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Repository '{parsed.owner}/{parsed.name}' is not registered in CogniCode.",
        )

    if parsed.is_deleted or parsed.branch != repo.default_branch:
        response.status_code = status.HTTP_200_OK
        return WebhookAckResponse(
            status="ignored",
            message=f"Push ignored (branch '{parsed.branch}' != default '{repo.default_branch}' or ref deleted).",
            event="push",
            delivery_id=delivery_id,
            repository_id=repo.id,
        )

    indexed_sha = _active_indexed_sha(repo)
    sync_event = RepositorySyncEvent(
        repository_id=repo.id,
        trigger_type=SyncTriggerType.WEBHOOK,
        delivery_id=delivery_id,
        from_commit_sha=indexed_sha or parsed.before_sha,
        to_commit_sha=parsed.after_sha,
        commit_message=parsed.commit_message,
        commit_author=parsed.commit_author,
        added_files=parsed.added_files,
        modified_files=parsed.modified_files,
        deleted_files=parsed.deleted_files,
        status=SyncStatus.PENDING,
        progress_pct=5,
    )
    db.add(sync_event)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        if delivery_id is not None:
            existing_delivery = await db.scalar(
                select(RepositorySyncEvent).where(RepositorySyncEvent.delivery_id == delivery_id)
            )
            response.status_code = status.HTTP_200_OK
            return WebhookAckResponse(
                status="duplicate",
                message="Duplicate webhook delivery ignored.",
                event="push",
                delivery_id=delivery_id,
                repository_id=existing_delivery.repository_id if existing_delivery else repo.id,
                sync_event_id=existing_delivery.id if existing_delivery else None,
            )
        raise
    except SQLAlchemyError as exc:
        await db.rollback()
        logger.error("Database failure recording GitHub webhook: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable.",
        ) from exc

    await db.refresh(sync_event)
    schedule_incremental_sync(repository_id=repo.id, sync_event_id=sync_event.id)
    logger.info(
        "Queued webhook sync for %s/%s (delivery=%s, commit=%s).",
        repo.owner,
        repo.name,
        delivery_id or "none",
        parsed.after_sha[:8],
    )
    return WebhookAckResponse(
        status="queued",
        message="Incremental synchronization queued from GitHub push webhook.",
        event="push",
        delivery_id=delivery_id,
        repository_id=repo.id,
        sync_event_id=sync_event.id,
    )
