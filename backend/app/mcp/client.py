"""Modular MCP client supporting in-process official MCPServer, stdio, and Streamable HTTP transports."""

from contextlib import asynccontextmanager
from dataclasses import dataclass, field
import json
import logging
from typing import Any, AsyncIterator

import anyio
import httpx
import httpx2
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.memory import create_client_server_memory_streams

from app.config import Settings, get_settings
from app.mcp.github_mcp_server import build_github_mcp_server

logger = logging.getLogger(__name__)

# Strict allowlist of GitHub MCP tools permitted by CogniCode Phase 7
ALLOWED_GITHUB_MCP_TOOLS = (
    "get_issue",
    "get_issue_comments",
    "create_branch",
    "push_files",
    "create_pull_request",
)
_WRITE_TOOLS = {"create_branch", "push_files", "create_pull_request"}


class MCPConnectionError(RuntimeError):
    """Raised when connecting to or initializing an MCP server fails."""


class MCPToolUnavailableError(RuntimeError):
    """Raised when a requested MCP tool is disallowed or unsupported by the server."""


class MCPPermissionError(PermissionError):
    """Raised when GitHub credentials/permissions are missing or rejected."""


class MCPExecutionError(RuntimeError):
    """Raised when an MCP tool call returns an execution failure."""


@dataclass(frozen=True, slots=True)
class MCPCapabilitiesSummary:
    """Discovered MCP server connection state and workflow tool availability."""

    connected: bool
    mode: str
    server_name: str | None = None
    available_tools: list[str] = field(default_factory=list)
    supported_workflow_tools: list[str] = field(default_factory=list)
    missing_tools: list[str] = field(default_factory=list)
    write_enabled: bool = False
    error: str | None = None


def _parse_tool_result(res: Any) -> dict[str, Any]:
    """Extract JSON payload or text error message from an MCP CallToolResult."""
    text_parts: list[str] = []
    for block in getattr(res, "content", []) or []:
        text = getattr(block, "text", None)
        if isinstance(text, str) and text.strip():
            text_parts.append(text.strip())
    joined = "\n".join(text_parts).strip()

    if getattr(res, "is_error", False):
        lower = joined.lower()
        if any(tok in lower for tok in ("github_token", "permission", "authentication", "401", "403")):
            raise MCPPermissionError(joined or "GitHub MCP permission error.")
        raise MCPExecutionError(joined or "GitHub MCP tool execution failed.")

    structured = getattr(res, "structured_content", None)
    if isinstance(structured, dict):
        return structured

    if joined:
        try:
            parsed = json.loads(joined)
            if isinstance(parsed, dict):
                return parsed
            return {"result": parsed}
        except json.JSONDecodeError:
            return {"text": joined}
    return {}


class GitHubMCPClient:
    """Client orchestrating MCP capability discovery and scoped GitHub tool invocation."""

    def __init__(
        self,
        settings: Settings | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self._http_client = http_client

    @asynccontextmanager
    async def _open_session(self) -> AsyncIterator[tuple[ClientSession, str]]:
        mode = (self.settings.github_mcp_mode or "builtin").strip().lower()

        if mode == "builtin":
            server = build_github_mcp_server(self.settings, http_client=self._http_client)
            lowlevel = server._lowlevel_server
            async with create_client_server_memory_streams() as (
                (client_read, client_write),
                (server_read, server_write),
            ):
                try:
                    async with anyio.create_task_group() as tg:
                        tg.start_soon(
                            lowlevel.run,
                            server_read,
                            server_write,
                            lowlevel.create_initialization_options(),
                        )
                        try:
                            async with ClientSession(client_read, client_write) as session:
                                init = await session.initialize()
                                yield session, init.server_info.name
                        finally:
                            tg.cancel_scope.cancel()
                except BaseExceptionGroup as eg:
                    exc: BaseException = eg
                    while isinstance(exc, BaseExceptionGroup) and len(exc.exceptions) == 1:
                        exc = exc.exceptions[0]
                    raise exc from None
            return

        if mode == "stdio":
            cmd = (self.settings.github_mcp_command or "").strip()
            if not cmd:
                raise MCPConnectionError(
                    "GITHUB_MCP_COMMAND is required when GITHUB_MCP_MODE='stdio'."
                )
            env: dict[str, str] = {}
            if self.settings.github_token_configured:
                env["GITHUB_TOKEN"] = self.settings.github_token.strip()
            params = StdioServerParameters(
                command=cmd,
                args=list(self.settings.github_mcp_args or []),
                env=env or None,
            )
            try:
                async with stdio_client(params) as (read, write):
                    async with ClientSession(read, write) as session:
                        init = await session.initialize()
                        yield session, init.server_info.name
            except Exception as exc:  # noqa: BLE001
                raise MCPConnectionError(
                    f"Failed to connect to stdio MCP server ({type(exc).__name__})."
                ) from exc
            return

        if mode == "remote_http":
            url = (self.settings.github_mcp_url or "").strip()
            if not url:
                raise MCPConnectionError(
                    "GITHUB_MCP_URL is required when GITHUB_MCP_MODE='remote_http'."
                )
            headers: dict[str, str] = {}
            if self.settings.github_token_configured:
                headers["Authorization"] = f"Bearer {self.settings.github_token.strip()}"
            try:
                async with httpx2.AsyncClient(
                    headers=headers,
                    timeout=self.settings.github_mcp_timeout_seconds,
                ) as mcp_http:
                    async with streamable_http_client(url, http_client=mcp_http) as (
                        read,
                        write,
                        _,
                    ):
                        async with ClientSession(read, write) as session:
                            init = await session.initialize()
                            yield session, init.server_info.name
            except Exception as exc:  # noqa: BLE001
                raise MCPConnectionError(
                    f"Failed to connect to remote HTTP MCP server ({type(exc).__name__})."
                ) from exc
            return

        raise MCPConnectionError(f"Unsupported GITHUB_MCP_MODE '{mode}'.")

    async def discover_capabilities(self) -> MCPCapabilitiesSummary:
        """Connect to the configured MCP server and inspect advertised tools."""
        mode = (self.settings.github_mcp_mode or "builtin").strip().lower()
        try:
            async with self._open_session() as (session, server_name):
                listed = await session.list_tools()
                server_tools = sorted(t.name for t in listed.tools)
                supported = [t for t in ALLOWED_GITHUB_MCP_TOOLS if t in server_tools]
                missing = [t for t in ALLOWED_GITHUB_MCP_TOOLS if t not in server_tools]
                return MCPCapabilitiesSummary(
                    connected=True,
                    mode=mode,
                    server_name=server_name,
                    available_tools=server_tools,
                    supported_workflow_tools=supported,
                    missing_tools=missing,
                    write_enabled=self.settings.github_token_configured
                    and all(wt in server_tools for wt in _WRITE_TOOLS),
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("GitHub MCP capability discovery failed: %s", type(exc).__name__)
            return MCPCapabilitiesSummary(
                connected=False,
                mode=mode,
                missing_tools=list(ALLOWED_GITHUB_MCP_TOOLS),
                write_enabled=False,
                error=str(exc),
            )

    async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Validate allowlist + capability discovery, then execute an MCP tool."""
        if tool_name not in ALLOWED_GITHUB_MCP_TOOLS:
            raise MCPToolUnavailableError(
                f"MCP tool '{tool_name}' is not permitted by CogniCode's security policy."
            )

        res = None
        async with self._open_session() as (session, _server_name):
            listed = await session.list_tools()
            advertised = {t.name for t in listed.tools}
            if tool_name in advertised:
                res = await session.call_tool(tool_name, arguments)

        if res is None:
            raise MCPToolUnavailableError(
                f"Connected MCP server does not expose required tool '{tool_name}'."
            )
        return _parse_tool_result(res)

    async def get_issue_with_comments(
        self,
        owner: str,
        repo: str,
        issue_number: int,
    ) -> dict[str, Any]:
        """Fetch issue metadata and comments via MCP tools."""
        issue = await self.call_tool(
            "get_issue",
            {"owner": owner, "repo": repo, "issue_number": issue_number},
        )
        comments_res = await self.call_tool(
            "get_issue_comments",
            {"owner": owner, "repo": repo, "issue_number": issue_number},
        )
        issue["comments"] = comments_res.get("comments", [])
        return issue

    async def create_branch(
        self,
        owner: str,
        repo: str,
        branch: str,
        from_branch: str,
    ) -> dict[str, Any]:
        return await self.call_tool(
            "create_branch",
            {
                "owner": owner,
                "repo": repo,
                "branch": branch,
                "from_branch": from_branch,
            },
        )

    async def push_files(
        self,
        owner: str,
        repo: str,
        branch: str,
        message: str,
        files: list[dict[str, Any]],
    ) -> dict[str, Any]:
        return await self.call_tool(
            "push_files",
            {
                "owner": owner,
                "repo": repo,
                "branch": branch,
                "message": message,
                "files": files,
            },
        )

    async def create_pull_request(
        self,
        owner: str,
        repo: str,
        title: str,
        body: str,
        head: str,
        base: str,
        draft: bool = True,
    ) -> dict[str, Any]:
        return await self.call_tool(
            "create_pull_request",
            {
                "owner": owner,
                "repo": repo,
                "title": title,
                "body": body,
                "head": head,
                "base": base,
                "draft": draft,
            },
        )
