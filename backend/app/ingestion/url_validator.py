"""Strict GitHub repository URL validation to prevent SSRF and path injection."""

import re
from dataclasses import dataclass
from urllib.parse import urlparse


_OWNER_PATTERN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")
_REPO_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,100}$")


class InvalidGitHubUrlError(ValueError):
    """Raised when a supplied repository URL fails strict GitHub validation."""


@dataclass(frozen=True, slots=True)
class ParsedGitHubRepo:
    """Normalized GitHub repository coordinates."""

    canonical_url: str
    owner: str
    name: str

    @property
    def slug(self) -> str:
        return f"{self.owner}/{self.name}"


def validate_github_repo_url(
    raw_url: str,
    allowed_hosts: tuple[str, ...] = ("github.com",),
) -> ParsedGitHubRepo:
    """Validate and normalize a public GitHub HTTPS repository URL.

    Rejects non-HTTPS schemes, embedded credentials, non-allowlisted hosts,
    query/fragment payloads, path traversal segments, and extra subpaths.
    """
    if not raw_url or not isinstance(raw_url, str):
        raise InvalidGitHubUrlError("Repository URL is required.")

    cleaned = raw_url.strip()
    if any(ch.isspace() for ch in cleaned):
        raise InvalidGitHubUrlError("Repository URL must not contain whitespace.")

    parsed = urlparse(cleaned)

    if parsed.scheme.lower() != "https":
        raise InvalidGitHubUrlError("Only HTTPS GitHub repository URLs are permitted.")

    if parsed.username or parsed.password:
        raise InvalidGitHubUrlError("Repository URL must not contain embedded credentials.")

    host = (parsed.hostname or "").lower()
    if host not in {h.lower() for h in allowed_hosts}:
        raise InvalidGitHubUrlError(
            f"Unsupported host '{host or 'unknown'}'. Only {', '.join(allowed_hosts)} is allowed."
        )

    if parsed.port is not None and parsed.port != 443:
        raise InvalidGitHubUrlError("Custom ports are not permitted in repository URLs.")

    if parsed.query or parsed.fragment or parsed.params:
        raise InvalidGitHubUrlError("Repository URL must not include query parameters or fragments.")

    segments = [seg for seg in parsed.path.split("/") if seg]
    if len(segments) != 2:
        raise InvalidGitHubUrlError(
            "Expected a repository URL in the format https://github.com/<owner>/<repo>."
        )

    owner, repo = segments[0], segments[1]
    if repo.endswith(".git"):
        repo = repo[:-4]

    if owner in {".", ".."} or repo in {".", ".."} or not repo:
        raise InvalidGitHubUrlError("Invalid owner or repository name.")

    if not _OWNER_PATTERN.match(owner):
        raise InvalidGitHubUrlError(f"Invalid GitHub owner name: '{owner}'.")

    if not _REPO_PATTERN.match(repo) or ".." in repo:
        raise InvalidGitHubUrlError(f"Invalid GitHub repository name: '{repo}'.")

    canonical_url = f"https://{host}/{owner}/{repo}"
    return ParsedGitHubRepo(canonical_url=canonical_url, owner=owner, name=repo)
