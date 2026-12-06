"""Repository registration, listing, inspection, and deletion endpoints."""

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.database import get_db
from app.ingestion.pipeline import schedule_ingestion
from app.ingestion.url_validator import InvalidGitHubUrlError, validate_github_repo_url
from app.models.enums import VersionStatus
from app.models.repository import Repository, RepositoryVersion
from app.schemas.repository import (
    RepositoryCreateRequest,
    RepositoryListResponse,
    RepositoryResponse,
    RepositoryVersionResponse,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/repositories", tags=["repositories"])


def _to_repository_response(repo: Repository) -> RepositoryResponse:
    latest_version = repo.versions[0] if repo.versions else None
    return RepositoryResponse(
        id=repo.id,
        url=repo.url,
        owner=repo.owner,
        name=repo.name,
        default_branch=repo.default_branch,
        description=repo.description,
        is_private=repo.is_private,
        active_version_id=repo.active_version_id,
        remote_head_sha=repo.remote_head_sha,
        remote_checked_at=repo.remote_checked_at,
        latest_version=(
            RepositoryVersionResponse.model_validate(latest_version)
            if latest_version is not None
            else None
        ),
        created_at=repo.created_at,
        updated_at=repo.updated_at,
    )


@router.post("", response_model=RepositoryResponse, status_code=status.HTTP_201_CREATED)
async def register_repository(
    payload: RepositoryCreateRequest,
    db: AsyncSession = Depends(get_db),
) -> RepositoryResponse:
    """Validate a GitHub repository URL and register it with an initial QUEUED snapshot."""
    settings = get_settings()
    try:
        parsed = validate_github_repo_url(
            payload.url,
            allowed_hosts=tuple(settings.allowed_github_hosts),
        )
    except InvalidGitHubUrlError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc

    try:
        existing = await db.scalar(
            select(Repository).where(Repository.url == parsed.canonical_url)
        )
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Repository '{parsed.slug}' is already registered.",
            )

        repo = Repository(
            url=parsed.canonical_url,
            owner=parsed.owner,
            name=parsed.name,
            default_branch=(payload.default_branch or "main").strip() or "main",
        )
        db.add(repo)
        await db.flush()

        initial_version = RepositoryVersion(
            repository_id=repo.id,
            commit_sha=f"queued-{uuid.uuid4().hex[:12]}",
            status=VersionStatus.QUEUED,
            progress_pct=0,
            stats_json={
                "note": "Queued for Git cloning and Tree-sitter AST indexing.",
            },
        )
        db.add(initial_version)
        await db.commit()

        schedule_ingestion(repo.id, initial_version.id)

        reloaded = await db.scalar(
            select(Repository)
            .options(selectinload(Repository.versions))
            .where(Repository.id == repo.id)
        )
        assert reloaded is not None
        return _to_repository_response(reloaded)
    except HTTPException:
        raise
    except SQLAlchemyError as exc:
        await db.rollback()
        logger.error("Database failure registering repository: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable. Ensure PostgreSQL with pgvector is running and migrated.",
        ) from exc


@router.get("", response_model=RepositoryListResponse)
async def list_repositories(db: AsyncSession = Depends(get_db)) -> RepositoryListResponse:
    """Return all registered repositories ordered by most recently updated."""
    try:
        result = await db.scalars(
            select(Repository)
            .options(selectinload(Repository.versions))
            .order_by(Repository.updated_at.desc())
        )
        repos = list(result.all())
        return RepositoryListResponse(
            items=[_to_repository_response(r) for r in repos],
            total=len(repos),
        )
    except SQLAlchemyError as exc:
        logger.error("Database failure listing repositories: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable. Ensure PostgreSQL with pgvector is running and migrated.",
        ) from exc


@router.get("/{repo_id}", response_model=RepositoryResponse)
async def get_repository(
    repo_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> RepositoryResponse:
    """Fetch a single repository and its latest snapshot state."""
    try:
        repo = await db.scalar(
            select(Repository)
            .options(selectinload(Repository.versions))
            .where(Repository.id == repo_id)
        )
    except SQLAlchemyError as exc:
        logger.error("Database failure fetching repository: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable.",
        ) from exc

    if repo is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Repository not found.")
    return _to_repository_response(repo)


@router.post("/{repo_id}/reingest", response_model=RepositoryResponse, status_code=status.HTTP_202_ACCEPTED)
async def reingest_repository(
    repo_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> RepositoryResponse:
    """Queue a fresh ingestion run for an existing repository."""
    try:
        repo = await db.scalar(
            select(Repository)
            .options(selectinload(Repository.versions))
            .where(Repository.id == repo_id)
        )
        if repo is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Repository not found."
            )

        in_progress = {
            VersionStatus.QUEUED,
            VersionStatus.CLONING,
            VersionStatus.DISCOVERING_FILES,
            VersionStatus.PARSING,
            VersionStatus.INDEXING,
            VersionStatus.EMBEDDING,
        }
        latest = repo.versions[0] if repo.versions else None
        if latest is not None and latest.status in in_progress:
            return _to_repository_response(repo)

        new_version = RepositoryVersion(
            repository_id=repo.id,
            commit_sha=f"queued-{uuid.uuid4().hex[:12]}",
            status=VersionStatus.QUEUED,
            progress_pct=0,
            stats_json={"note": "Manual re-ingestion queued."},
        )
        db.add(new_version)
        await db.commit()

        schedule_ingestion(repo.id, new_version.id)

        reloaded = await db.scalar(
            select(Repository)
            .options(selectinload(Repository.versions))
            .where(Repository.id == repo.id)
        )
        assert reloaded is not None
        return _to_repository_response(reloaded)
    except HTTPException:
        raise
    except SQLAlchemyError as exc:
        await db.rollback()
        logger.error("Database failure re-ingesting repository: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable.",
        ) from exc


@router.delete("/{repo_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_repository(
    repo_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> None:
    """Delete a registered repository and its cascading snapshot records."""
    try:
        repo = await db.scalar(select(Repository).where(Repository.id == repo_id))
        if repo is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Repository not found."
            )
        await db.delete(repo)
        await db.commit()
    except HTTPException:
        raise
    except SQLAlchemyError as exc:
        await db.rollback()
        logger.error("Database failure deleting repository: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable.",
        ) from exc
