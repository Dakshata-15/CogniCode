"""Unit tests for strict GitHub repository URL validation."""

import pytest

from app.ingestion.url_validator import InvalidGitHubUrlError, validate_github_repo_url


@pytest.mark.parametrize(
    ("raw_url", "expected_owner", "expected_repo", "expected_canonical"),
    [
        (
            "https://github.com/spring-projects/spring-petclinic",
            "spring-projects",
            "spring-petclinic",
            "https://github.com/spring-projects/spring-petclinic",
        ),
        (
            "https://github.com/tiangolo/fastapi/",
            "tiangolo",
            "fastapi",
            "https://github.com/tiangolo/fastapi",
        ),
        (
            "https://GITHUB.COM/pallets/flask.git",
            "pallets",
            "flask",
            "https://github.com/pallets/flask",
        ),
        (
            "  https://github.com/vercel/next.js  ",
            "vercel",
            "next.js",
            "https://github.com/vercel/next.js",
        ),
    ],
)
def test_valid_github_urls(
    raw_url: str,
    expected_owner: str,
    expected_repo: str,
    expected_canonical: str,
) -> None:
    parsed = validate_github_repo_url(raw_url)
    assert parsed.owner == expected_owner
    assert parsed.name == expected_repo
    assert parsed.canonical_url == expected_canonical


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "http://github.com/owner/repo",
        "file:///etc/passwd",
        "git@github.com:owner/repo.git",
        "https://user:pass@github.com/owner/repo",
        "https://gitlab.com/owner/repo",
        "https://127.0.0.1/owner/repo",
        "https://github.com:8443/owner/repo",
        "https://github.com/owner",
        "https://github.com/owner/repo/tree/main",
        "https://github.com/owner/repo?token=abc",
        "https://github.com/owner/repo#readme",
        "https://github.com/../repo",
        "https://github.com/owner/..repo",
        "https://github.com/owner/repo with space",
    ],
)
def test_invalid_github_urls_rejected(bad_url: str) -> None:
    with pytest.raises(InvalidGitHubUrlError):
        validate_github_repo_url(bad_url)
