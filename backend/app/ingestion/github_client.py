"""GitHub REST API metadata client with safe error handling and secret protection."""

from dataclasses import dataclass
import logging

import httpx

from app.config import Settings

logger = logging.getLogger(__name__)


class GitHubMetadataError(RuntimeError):
    """Raised when repository metadata lookup fails definitively (e.g. 404 or private)."""


@dataclass(frozen=True, slots=True)
class GitHubRepoMetadata:
    """Sanitized public repository metadata fetched from GitHub REST API."""

    owner: str
    name: str
    default_branch: str
    description: str | None
    is_private: bool
    size_kb: int
    stargazers_count: int


async def fetch_repository_metadata(
    owner: str,
    name: str,
    settings: Settings,
) -> GitHubRepoMetadata | None:
    """Fetch repository metadata from api.github.com.

    Returns None on transient rate-limit/network errors so git clone can proceed
    for public repositories, while raising GitHubMetadataError for 404/private
    or oversized repositories.
    """
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "CogniCode-Ingestion/0.2",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if settings.github_token_configured:
        headers["Authorization"] = f"Bearer {settings.github_token}"

    url = f"https://api.github.com/repos/{owner}/{name}"
    try:
        async with httpx.AsyncClient(timeout=settings.github_api_timeout_seconds) as client:
            resp = await client.get(url, headers=headers)
    except httpx.HTTPError as exc:
        logger.warning("GitHub metadata request failed (%s); falling back to git clone.", type(exc).__name__)
        return None

    if resp.status_code == 404:
        raise GitHubMetadataError(
            f"GitHub repository '{owner}/{name}' was not found or is private."
        )
    if resp.status_code == 403:
        # Rate limit or forbidden
        remaining = resp.headers.get("X-RateLimit-Remaining")
        if remaining == "0":
            logger.warning("GitHub REST API rate limit reached; proceeding directly to git clone.")
            return None
        raise GitHubMetadataError(f"Access denied to GitHub repository '{owner}/{name}'.")
    if resp.status_code >= 400:
        logger.warning("GitHub metadata returned HTTP %s; falling back to git clone.", resp.status_code)
        return None

    data = resp.json()
    size_kb = int(data.get("size") or 0)
    is_private = bool(data.get("private", False))
    if is_private:
        raise GitHubMetadataError("Private repositories are not supported in public ingestion mode.")

    max_kb = settings.max_repo_size_mb * 1024
    if size_kb > max_kb:
        raise GitHubMetadataError(
            f"Repository size ({size_kb // 1024} MB) exceeds configured limit ({settings.max_repo_size_mb} MB)."
        )

    return GitHubRepoMetadata(
        owner=owner,
        name=name,
        default_branch=str(data.get("default_branch") or "main"),
        description=data.get("description"),
        is_private=is_private,
        size_kb=size_kb,
        stargazers_count=int(data.get("stargazers_count") or 0),
    )
