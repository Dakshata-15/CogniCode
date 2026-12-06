"""Phase 7 GitHub contribution assistant domain services."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import VersionStatus
from app.models.repository import Repository, RepositoryVersion


async def get_active_version_for_repo(
    repo: Repository,
    db: AsyncSession,
) -> RepositoryVersion:
    """Resolve the active completed RepositoryVersion for a Repository."""
    if repo.active_version_id is not None:
        version = await db.scalar(
            select(RepositoryVersion).where(RepositoryVersion.id == repo.active_version_id)
        )
        if version is not None:
            return version

    fallback = await db.scalar(
        select(RepositoryVersion)
        .where(
            RepositoryVersion.repository_id == repo.id,
            RepositoryVersion.status.in_([VersionStatus.COMPLETED, VersionStatus.READY]),
        )
        .order_by(RepositoryVersion.created_at.desc())
        .limit(1)
    )
    if fallback is None:
        raise ValueError(f"Repository '{repo.owner}/{repo.name}' has no indexed snapshot yet.")
    return fallback
