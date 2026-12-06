"""GitHub REST API metadata client with safe error handling and secret protection."""

from dataclasses import dataclass
import logging

import httpx

from app.config import Settings

logger = logging.getLogger(__name__)


class GitHubMetadataError(RuntimeError):
    """Raised when repository metadata lookup fails definitively (e.g. 404 or private)."""


class GitHubRateLimitError(RuntimeError):
    """Raised when GitHub REST API rate limits a request (HTTP 403 remaining=0 or 429)."""


class GitHubApiError(RuntimeError):
    """Raised when GitHub REST API fails due to network or server errors."""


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


@dataclass(frozen=True, slots=True)
class GitHubCommitInfo:
    """Sanitized commit metadata from GitHub REST API."""

    sha: str
    message: str | None
    author: str | None
    committed_at: str | None
    html_url: str | None = None


@dataclass(frozen=True, slots=True)
class GitHubRenamedFile:
    """File path rename detected across commits."""

    old_path: str
    new_path: str


@dataclass(frozen=True, slots=True)
class GitHubCompareDiff:
    """Result of comparing base_sha...head_sha via GitHub REST API."""

    base_sha: str
    head_sha: str
    status: str
    ahead_by: int
    behind_by: int
    total_commits: int
    added_files: list[str]
    modified_files: list[str]
    deleted_files: list[str]
    renamed_files: list[GitHubRenamedFile]
    commits: list[GitHubCommitInfo]


def _github_headers(settings: Settings) -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "CogniCode-Ingestion/0.6",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if settings.github_token_configured:
        headers["Authorization"] = f"Bearer {settings.github_token}"
    return headers


def _is_rate_limited(resp: httpx.Response) -> bool:
    if resp.status_code == 429:
        return True
    if resp.status_code == 403:
        if resp.headers.get("X-RateLimit-Remaining") == "0":
            return True
        if "rate limit" in (resp.text or "").lower():
            return True
    return False


def _rate_limit_message(resp: httpx.Response) -> str:
    retry_after = resp.headers.get("Retry-After")
    reset_ts = resp.headers.get("X-RateLimit-Reset")
    if retry_after:
        return f"GitHub API rate limit exceeded. Retry after {retry_after} seconds."
    if reset_ts:
        return f"GitHub API rate limit exceeded (reset epoch {reset_ts}). Configure GITHUB_TOKEN in backend/.env for higher limits."
    return "GitHub API rate limit exceeded. Configure GITHUB_TOKEN in backend/.env for higher limits."


async def _github_get(
    url: str,
    settings: Settings,
    http_client: httpx.AsyncClient | None = None,
) -> httpx.Response:
    headers = _github_headers(settings)
    if http_client is not None:
        return await http_client.get(url, headers=headers)
    async with httpx.AsyncClient(timeout=settings.github_api_timeout_seconds) as client:
        return await client.get(url, headers=headers)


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
    url = f"https://api.github.com/repos/{owner}/{name}"
    try:
        resp = await _github_get(url, settings)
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


async def fetch_latest_commit(
    owner: str,
    name: str,
    branch: str,
    settings: Settings,
    http_client: httpx.AsyncClient | None = None,
) -> GitHubCommitInfo:
    """Fetch the latest commit metadata for owner/name on the given branch."""
    url = f"https://api.github.com/repos/{owner}/{name}/commits/{branch}"
    try:
        resp = await _github_get(url, settings, http_client=http_client)
    except httpx.HTTPError as exc:
        raise GitHubApiError(
            f"GitHub API request failed while checking commits ({type(exc).__name__})."
        ) from exc

    if _is_rate_limited(resp):
        raise GitHubRateLimitError(_rate_limit_message(resp))
    if resp.status_code == 404:
        raise GitHubMetadataError(
            f"Branch '{branch}' or repository '{owner}/{name}' was not found on GitHub."
        )
    if resp.status_code in {401, 403}:
        raise GitHubMetadataError(
            f"Access denied querying GitHub commits for '{owner}/{name}'."
        )
    if resp.status_code >= 400:
        raise GitHubApiError(f"GitHub API returned HTTP {resp.status_code} fetching latest commit.")

    data = resp.json()
    commit_obj = data.get("commit") or {}
    author_obj = commit_obj.get("author") or {}
    raw_msg = commit_obj.get("message")
    summary_msg = raw_msg.splitlines()[0][:300] if isinstance(raw_msg, str) and raw_msg else None
    return GitHubCommitInfo(
        sha=str(data.get("sha") or ""),
        message=summary_msg,
        author=author_obj.get("name"),
        committed_at=author_obj.get("date"),
        html_url=data.get("html_url"),
    )


async def compare_commits(
    owner: str,
    name: str,
    base_sha: str,
    head_sha: str,
    settings: Settings,
    http_client: httpx.AsyncClient | None = None,
) -> GitHubCompareDiff:
    """Compare two commits via GitHub REST API to obtain file diffs and commit history."""
    url = f"https://api.github.com/repos/{owner}/{name}/compare/{base_sha}...{head_sha}"
    try:
        resp = await _github_get(url, settings, http_client=http_client)
    except httpx.HTTPError as exc:
        raise GitHubApiError(
            f"GitHub API request failed while comparing commits ({type(exc).__name__})."
        ) from exc

    if _is_rate_limited(resp):
        raise GitHubRateLimitError(_rate_limit_message(resp))
    if resp.status_code == 404:
        raise GitHubMetadataError(
            f"Unable to compare commits {base_sha[:8]}...{head_sha[:8]} in '{owner}/{name}'."
        )
    if resp.status_code in {401, 403}:
        raise GitHubMetadataError(
            f"Access denied comparing commits in '{owner}/{name}'."
        )
    if resp.status_code >= 400:
        raise GitHubApiError(f"GitHub API returned HTTP {resp.status_code} comparing commits.")

    data = resp.json()
    added: list[str] = []
    modified: list[str] = []
    deleted: list[str] = []
    renamed: list[GitHubRenamedFile] = []

    for item in data.get("files") or []:
        fstatus = str(item.get("status") or "").lower()
        filename = str(item.get("filename") or "")
        if not filename:
            continue
        if fstatus == "added":
            added.append(filename)
        elif fstatus == "removed":
            deleted.append(filename)
        elif fstatus == "renamed":
            prev_name = str(item.get("previous_filename") or "")
            if prev_name:
                renamed.append(GitHubRenamedFile(old_path=prev_name, new_path=filename))
            else:
                added.append(filename)
        else:
            # modified, changed, copied
            modified.append(filename)

    commits: list[GitHubCommitInfo] = []
    for c in data.get("commits") or []:
        c_obj = c.get("commit") or {}
        a_obj = c_obj.get("author") or {}
        raw_msg = c_obj.get("message")
        summary_msg = raw_msg.splitlines()[0][:300] if isinstance(raw_msg, str) and raw_msg else None
        commits.append(
            GitHubCommitInfo(
                sha=str(c.get("sha") or ""),
                message=summary_msg,
                author=a_obj.get("name"),
                committed_at=a_obj.get("date"),
                html_url=c.get("html_url"),
            )
        )

    return GitHubCompareDiff(
        base_sha=base_sha,
        head_sha=head_sha,
        status=str(data.get("status") or "ahead"),
        ahead_by=int(data.get("ahead_by") or 0),
        behind_by=int(data.get("behind_by") or 0),
        total_commits=int(data.get("total_commits") or len(commits)),
        added_files=added,
        modified_files=modified,
        deleted_files=deleted,
        renamed_files=renamed,
        commits=commits,
    )
