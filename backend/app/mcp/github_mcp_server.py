"""Official MCP SDK server exposing strictly scoped GitHub read/write tools for Phase 7."""

import base64
import logging
import re
from typing import Any

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from app.config import Settings, get_settings
from app.ingestion.secret_scanner import contains_inline_secret, is_sensitive_filename

logger = logging.getLogger(__name__)

_BRANCH_RE = re.compile(r"^[A-Za-z0-9._/-]{1,120}$")
_PROTECTED_BRANCHES = {"main", "master", "develop", "production"}
_TOKEN_REDACT_RE = re.compile(
    r"(ghp_[0-9A-Za-z]+|github_pat_[0-9A-Za-z_]+|sk-[0-9A-Za-z_-]+|Bearer\s+\S+)",
    re.IGNORECASE,
)


def _redact(text: str, settings: Settings) -> str:
    cleaned = text
    if settings.github_token and settings.github_token.strip():
        cleaned = cleaned.replace(settings.github_token.strip(), "[REDACTED]")
    return _TOKEN_REDACT_RE.sub("[REDACTED]", cleaned)


def validate_safe_branch_name(branch: str, allow_protected: bool = False) -> str:
    """Validate Git branch names and block direct writes to protected default branches."""
    cleaned = (branch or "").strip()
    if (
        not cleaned
        or not _BRANCH_RE.match(cleaned)
        or ".." in cleaned
        or cleaned.startswith(("/", "-", "."))
        or cleaned.endswith(("/", ".", ".lock"))
        or "//" in cleaned
    ):
        raise ValueError(f"Invalid Git branch name: '{branch}'.")
    if not allow_protected and cleaned.lower() in _PROTECTED_BRANCHES:
        raise ValueError(
            f"Direct modifications to protected branch '{cleaned}' are forbidden; use a feature branch."
        )
    return cleaned


def validate_safe_repo_path(path: str) -> str:
    """Validate a repository-relative file path against traversal, absolute paths, and secrets."""
    raw = (path or "").strip()
    if not raw or raw.startswith(("/", "\\")) or "\\" in raw or "\x00" in raw:
        raise ValueError(f"Invalid repository path '{path}': must be POSIX-relative.")
    if re.match(r"^[A-Za-z]:", raw):
        raise ValueError(f"Invalid repository path '{path}': drive prefixes are disallowed.")
    parts = raw.split("/")
    if any(p in {"", ".", "..", ".git"} for p in parts):
        raise ValueError(f"Invalid repository path '{path}': traversal or '.git' segment disallowed.")
    if is_sensitive_filename(raw):
        raise ValueError(f"Modifying sensitive credential/environment file '{path}' is forbidden.")
    return raw


def _gh_headers(settings: Settings, require_token: bool = False) -> dict[str, str]:
    if require_token and not settings.github_token_configured:
        raise ToolError(
            "GITHUB_TOKEN is not configured in backend/.env. A GitHub Personal Access Token with repository write permissions is required for this action."
        )
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "CogniCode-MCP/0.7",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if settings.github_token_configured:
        headers["Authorization"] = f"Bearer {settings.github_token.strip()}"
    return headers


async def _gh_request(
    method: str,
    url: str,
    settings: Settings,
    http_client: httpx.AsyncClient | None = None,
    require_token: bool = False,
    json_body: dict[str, Any] | None = None,
) -> dict[str, Any] | list[Any]:
    headers = _gh_headers(settings, require_token=require_token)
    try:
        if http_client is not None:
            resp = await http_client.request(method, url, headers=headers, json=json_body)
        else:
            async with httpx.AsyncClient(timeout=settings.github_api_timeout_seconds) as client:
                resp = await client.request(method, url, headers=headers, json=json_body)
    except httpx.HTTPError as exc:
        raise ToolError(
            f"GitHub API request failed ({type(exc).__name__})."
        ) from exc

    if resp.status_code == 401:
        raise ToolError("GitHub authentication failed: invalid or expired GITHUB_TOKEN.")
    if resp.status_code == 403:
        if resp.headers.get("X-RateLimit-Remaining") == "0" or "rate limit" in resp.text.lower():
            raise ToolError("GitHub API rate limit exceeded. Configure or refresh GITHUB_TOKEN.")
        raise ToolError(
            "GitHub API permission denied (HTTP 403). Ensure GITHUB_TOKEN has sufficient repository scopes."
        )
    if resp.status_code == 429:
        raise ToolError("GitHub API rate limit exceeded (HTTP 429). Please retry later.")
    if resp.status_code == 404:
        raise ToolError(f"GitHub resource not found at {url}.")
    if resp.status_code >= 400:
        detail = ""
        try:
            payload = resp.json()
            if isinstance(payload, dict) and payload.get("message"):
                detail = f": {_redact(str(payload['message']), settings)}"
        except Exception:  # noqa: BLE001
            detail = ""
        raise ToolError(f"GitHub API returned HTTP {resp.status_code}{detail}")

    return resp.json()


def build_github_mcp_server(
    settings: Settings | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> MCPServer:
    """Create an official MCPServer exposing CogniCode's allowlisted GitHub workflow tools."""
    cfg = settings or get_settings()
    server = MCPServer("cognicode-github-mcp")

    @server.tool(
        name="get_issue",
        description="Fetch a GitHub repository issue's title, body, labels, author, state, and URL.",
    )
    async def get_issue(owner: str, repo: str, issue_number: int) -> dict[str, Any]:
        if issue_number < 1:
            raise ToolError("issue_number must be a positive integer.")
        data = await _gh_request(
            "GET",
            f"https://api.github.com/repos/{owner}/{repo}/issues/{issue_number}",
            cfg,
            http_client=http_client,
        )
        assert isinstance(data, dict)
        if "pull_request" in data:
            raise ToolError(
                f"#{issue_number} in {owner}/{repo} is a Pull Request, not an Issue. Please provide an Issue number or Issue URL."
            )
        user_obj = data.get("user") if isinstance(data.get("user"), dict) else {}
        labels = [
            str(lbl.get("name"))
            for lbl in (data.get("labels") or [])
            if isinstance(lbl, dict) and lbl.get("name")
        ]
        return {
            "number": int(data.get("number") or issue_number),
            "title": str(data.get("title") or ""),
            "body": str(data.get("body") or ""),
            "state": str(data.get("state") or "open"),
            "author": str(user_obj.get("login") or "unknown"),
            "labels": labels,
            "comments_count": int(data.get("comments") or 0),
            "html_url": str(data.get("html_url") or f"https://github.com/{owner}/{repo}/issues/{issue_number}"),
            "created_at": data.get("created_at"),
            "updated_at": data.get("updated_at"),
        }

    @server.tool(
        name="get_issue_comments",
        description="Fetch up to 30 comments on a GitHub repository issue.",
    )
    async def get_issue_comments(owner: str, repo: str, issue_number: int) -> dict[str, Any]:
        if issue_number < 1:
            raise ToolError("issue_number must be a positive integer.")
        data = await _gh_request(
            "GET",
            f"https://api.github.com/repos/{owner}/{repo}/issues/{issue_number}/comments?per_page=30",
            cfg,
            http_client=http_client,
        )
        assert isinstance(data, list)
        comments = []
        for item in data:
            if not isinstance(item, dict):
                continue
            user_obj = item.get("user") if isinstance(item.get("user"), dict) else {}
            comments.append(
                {
                    "id": item.get("id"),
                    "author": str(user_obj.get("login") or "unknown"),
                    "body": str(item.get("body") or "")[:4000],
                    "created_at": item.get("created_at"),
                }
            )
        return {"issue_number": issue_number, "comments": comments}

    @server.tool(
        name="create_branch",
        description="Create a new branch in a GitHub repository from a base branch.",
    )
    async def create_branch(
        owner: str,
        repo: str,
        branch: str,
        from_branch: str = "main",
    ) -> dict[str, Any]:
        safe_branch = validate_safe_branch_name(branch, allow_protected=False)
        safe_base = validate_safe_branch_name(from_branch, allow_protected=True)

        ref_data = await _gh_request(
            "GET",
            f"https://api.github.com/repos/{owner}/{repo}/git/ref/heads/{safe_base}",
            cfg,
            http_client=http_client,
            require_token=True,
        )
        assert isinstance(ref_data, dict)
        obj = ref_data.get("object") if isinstance(ref_data.get("object"), dict) else {}
        base_sha = str(obj.get("sha") or "")
        if not base_sha:
            raise RuntimeError(f"Unable to resolve base branch '{safe_base}' SHA.")

        created = await _gh_request(
            "POST",
            f"https://api.github.com/repos/{owner}/{repo}/git/refs",
            cfg,
            http_client=http_client,
            require_token=True,
            json_body={"ref": f"refs/heads/{safe_branch}", "sha": base_sha},
        )
        assert isinstance(created, dict)
        return {
            "branch": safe_branch,
            "from_branch": safe_base,
            "base_sha": base_sha,
            "ref": created.get("ref", f"refs/heads/{safe_branch}"),
            "html_url": f"https://github.com/{owner}/{repo}/tree/{safe_branch}",
        }

    @server.tool(
        name="push_files",
        description="Commit and push validated file modifications/additions/deletions to a non-default GitHub branch.",
    )
    async def push_files(
        owner: str,
        repo: str,
        branch: str,
        message: str,
        files: list[dict[str, Any]],
    ) -> dict[str, Any]:
        safe_branch = validate_safe_branch_name(branch, allow_protected=False)
        if not files:
            raise ValueError("At least one file change is required to create a commit.")
        commit_msg = (message or "").strip()
        if not commit_msg:
            raise ValueError("Commit message must not be empty.")

        validated_files: list[dict[str, Any]] = []
        for item in files:
            path = validate_safe_repo_path(str(item.get("path") or ""))
            action = str(item.get("action") or "modify").lower()
            if action not in {"modify", "create", "delete"}:
                raise ValueError(f"Unsupported patch action '{action}' on '{path}'.")
            content = item.get("content")
            if action != "delete":
                if not isinstance(content, str):
                    raise ValueError(f"File '{path}' requires string content for '{action}'.")
                if contains_inline_secret(content):
                    raise ValueError(
                        f"Refusing to commit '{path}': detected potential hardcoded secret/credential."
                    )
            validated_files.append({"path": path, "action": action, "content": content})

        # 1. Resolve current branch HEAD commit & base tree
        branch_ref = await _gh_request(
            "GET",
            f"https://api.github.com/repos/{owner}/{repo}/git/ref/heads/{safe_branch}",
            cfg,
            http_client=http_client,
            require_token=True,
        )
        assert isinstance(branch_ref, dict)
        head_sha = str((branch_ref.get("object") or {}).get("sha") or "")
        head_commit = await _gh_request(
            "GET",
            f"https://api.github.com/repos/{owner}/{repo}/git/commits/{head_sha}",
            cfg,
            http_client=http_client,
            require_token=True,
        )
        assert isinstance(head_commit, dict)
        base_tree_sha = str((head_commit.get("tree") or {}).get("sha") or "")

        # 2. Create blobs & tree entries
        tree_entries: list[dict[str, Any]] = []
        for vf in validated_files:
            if vf["action"] == "delete":
                tree_entries.append(
                    {"path": vf["path"], "mode": "100644", "type": "blob", "sha": None}
                )
            else:
                b64 = base64.b64encode(vf["content"].encode("utf-8")).decode("ascii")
                blob = await _gh_request(
                    "POST",
                    f"https://api.github.com/repos/{owner}/{repo}/git/blobs",
                    cfg,
                    http_client=http_client,
                    require_token=True,
                    json_body={"content": b64, "encoding": "base64"},
                )
                assert isinstance(blob, dict)
                tree_entries.append(
                    {
                        "path": vf["path"],
                        "mode": "100644",
                        "type": "blob",
                        "sha": blob["sha"],
                    }
                )

        new_tree = await _gh_request(
            "POST",
            f"https://api.github.com/repos/{owner}/{repo}/git/trees",
            cfg,
            http_client=http_client,
            require_token=True,
            json_body={"base_tree": base_tree_sha, "tree": tree_entries},
        )
        assert isinstance(new_tree, dict)

        new_commit = await _gh_request(
            "POST",
            f"https://api.github.com/repos/{owner}/{repo}/git/commits",
            cfg,
            http_client=http_client,
            require_token=True,
            json_body={
                "message": commit_msg,
                "tree": new_tree["sha"],
                "parents": [head_sha],
            },
        )
        assert isinstance(new_commit, dict)

        await _gh_request(
            "PATCH",
            f"https://api.github.com/repos/{owner}/{repo}/git/refs/heads/{safe_branch}",
            cfg,
            http_client=http_client,
            require_token=True,
            json_body={"sha": new_commit["sha"], "force": False},
        )
        return {
            "branch": safe_branch,
            "commit_sha": new_commit["sha"],
            "files_committed": [vf["path"] for vf in validated_files],
            "html_url": f"https://github.com/{owner}/{repo}/commit/{new_commit['sha']}",
        }

    @server.tool(
        name="create_pull_request",
        description="Open a GitHub pull request (defaults to draft=True) from a feature branch.",
    )
    async def create_pull_request(
        owner: str,
        repo: str,
        title: str,
        body: str,
        head: str,
        base: str,
        draft: bool = True,
    ) -> dict[str, Any]:
        safe_head = validate_safe_branch_name(head, allow_protected=False)
        safe_base = validate_safe_branch_name(base, allow_protected=True)
        if not title.strip():
            raise ValueError("Pull request title must not be empty.")

        pr = await _gh_request(
            "POST",
            f"https://api.github.com/repos/{owner}/{repo}/pulls",
            cfg,
            http_client=http_client,
            require_token=True,
            json_body={
                "title": title.strip()[:250],
                "body": body.strip(),
                "head": safe_head,
                "base": safe_base,
                "draft": bool(draft),
            },
        )
        assert isinstance(pr, dict)
        return {
            "number": int(pr.get("number") or 0),
            "title": str(pr.get("title") or title),
            "state": str(pr.get("state") or "open"),
            "draft": bool(pr.get("draft", draft)),
            "head": safe_head,
            "base": safe_base,
            "html_url": str(pr.get("html_url") or ""),
        }

    return server


if __name__ == "__main__":
    build_github_mcp_server().run()
