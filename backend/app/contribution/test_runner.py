"""Controlled, allowlist-restricted test runner for verifying proposed patches in a disposable sandbox."""

import asyncio
from datetime import datetime, timezone
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from typing import Any

from app.config import Settings, get_settings
from app.ingestion.git_cloner import temporary_git_clone
from app.mcp.github_mcp_server import validate_safe_repo_path
from app.models.repository import Repository

_TOKEN_REDACT_RE = re.compile(
    r"(AIza[0-9A-Za-z_-]{10,}|sk-[0-9A-Za-z_-]{10,}|ghp_[0-9A-Za-z]+|github_pat_[0-9A-Za-z_]+|Bearer\s+\S+)",
    re.IGNORECASE,
)


class DisallowedTestCommandError(ValueError):
    """Raised when a requested test runner or path violates execution allowlist rules."""


# Strictly allowlisted runner profiles (arbitrary commands from issues or AI output are forbidden)
ALLOWED_TEST_PROFILES: dict[str, dict[str, Any]] = {
    "pytest": {
        "label": "Pytest (Python)",
        "cmd": [sys.executable, "-m", "pytest", "-q"],
        "supports_paths": True,
    },
    "npm_test": {
        "label": "NPM Test (JS/TS)",
        "cmd": ["npm", "test", "--", "--watchAll=false"],
        "supports_paths": False,
    },
    "maven_test": {
        "label": "Maven Test (Java)",
        "cmd": ["mvn", "-B", "test"],
        "supports_paths": False,
    },
    "gradle_test": {
        "label": "Gradle Test (Java)",
        "cmd": ["gradle", "test", "--no-daemon"],
        "supports_paths": False,
    },
}


def _sanitize_output(text: str, settings: Settings) -> str:
    cleaned = text or ""
    for secret in (settings.github_token, settings.openai_api_key, settings.github_webhook_secret):
        if secret and secret.strip():
            cleaned = cleaned.replace(secret.strip(), "[REDACTED]")
    cleaned = _TOKEN_REDACT_RE.sub("[REDACTED]", cleaned)
    return cleaned[-6000:]


def build_allowlisted_command(
    runner_profile: str,
    target_test_paths: list[str] | None = None,
    working_dir: Path | None = None,
) -> list[str]:
    """Build a strict, shell-free allowlisted command vector."""
    profile_key = (runner_profile or "").strip().lower()
    if profile_key not in ALLOWED_TEST_PROFILES:
        raise DisallowedTestCommandError(
            f"Test runner '{runner_profile}' is not permitted. Allowed profiles: {', '.join(sorted(ALLOWED_TEST_PROFILES))}."
        )

    spec = ALLOWED_TEST_PROFILES[profile_key]
    cmd = list(spec["cmd"])

    if profile_key == "maven_test" and working_dir is not None:
        mvnw = working_dir / ("mvnw.cmd" if sys.platform == "win32" else "mvnw")
        if mvnw.is_file():
            cmd[0] = str(mvnw)

    if target_test_paths:
        if not spec["supports_paths"]:
            raise DisallowedTestCommandError(
                f"Runner profile '{profile_key}' does not accept arbitrary file arguments."
            )
        for raw_path in target_test_paths:
            safe_rel = validate_safe_repo_path(raw_path)
            if safe_rel.startswith("-"):
                raise DisallowedTestCommandError(f"Invalid test path '{raw_path}'.")
            if working_dir is not None:
                candidate = (working_dir / safe_rel).resolve()
                if not candidate.is_relative_to(working_dir.resolve()):
                    raise DisallowedTestCommandError(f"Path traversal rejected: '{raw_path}'.")
                if not candidate.exists():
                    raise DisallowedTestCommandError(f"Test file '{safe_rel}' does not exist in sandbox.")
            cmd.append(safe_rel)

    return cmd


def _apply_patch_to_sandbox(sandbox_root: Path, patch_files: list[dict[str, Any]]) -> list[str]:
    applied: list[str] = []
    resolved_root = sandbox_root.resolve()
    for item in patch_files:
        safe_path = validate_safe_repo_path(str(item.get("file_path") or ""))
        target = (resolved_root / safe_path).resolve()
        if not target.is_relative_to(resolved_root):
            raise DisallowedTestCommandError(f"Unsafe patch path '{safe_path}'.")
        action = str(item.get("action") or "modify").lower()
        if action == "delete":
            if target.exists():
                target.unlink()
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(str(item.get("proposed_content") or ""), encoding="utf-8")
        applied.append(safe_path)
    return applied


def _run_subprocess_sync(
    cmd: list[str],
    cwd: Path,
    timeout_seconds: int,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_seconds,
        shell=False,
    )


async def run_sandboxed_tests(
    repo: Repository,
    runner_profile: str,
    patch_files: list[dict[str, Any]] | None = None,
    target_test_paths: list[str] | None = None,
    settings: Settings | None = None,
    clone_url_override: str | None = None,
    timeout_seconds: int = 90,
) -> dict[str, Any]:
    """Clone into an isolated temp directory, optionally apply patch, and run allowlisted tests."""
    cfg = settings or get_settings()
    # Validate runner profile and paths upfront before cloning
    build_allowlisted_command(runner_profile, target_test_paths, working_dir=None)

    t0 = time.perf_counter()
    executed_at = datetime.now(timezone.utc).isoformat()
    applied_files: list[str] = []

    async with temporary_git_clone(
        clone_url=clone_url_override or repo.url,
        branch=repo.default_branch,
        storage_root=cfg.repo_storage_dir,
        timeout_seconds=cfg.clone_timeout_seconds,
        max_repo_size_mb=cfg.max_repo_size_mb,
    ) as cloned:
        if patch_files:
            applied_files = _apply_patch_to_sandbox(cloned.local_path, patch_files)

        cmd = build_allowlisted_command(
            runner_profile=runner_profile,
            target_test_paths=target_test_paths,
            working_dir=cloned.local_path,
        )
        exe = cmd[0]
        if not Path(exe).is_file() and shutil.which(exe) is None:
            return {
                "runner_profile": runner_profile,
                "command": " ".join(cmd),
                "applied_patch_files": applied_files,
                "status": "unavailable",
                "exit_code": None,
                "stdout": "",
                "stderr": f"Required test executable '{exe}' is not installed on this host.",
                "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "executed_at": executed_at,
                "actually_executed": False,
            }

        try:
            proc = await asyncio.to_thread(
                _run_subprocess_sync, cmd, cloned.local_path, timeout_seconds
            )
            duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            return {
                "runner_profile": runner_profile,
                "command": " ".join(cmd),
                "applied_patch_files": applied_files,
                "status": "passed" if proc.returncode == 0 else "failed",
                "exit_code": proc.returncode,
                "stdout": _sanitize_output(proc.stdout, cfg),
                "stderr": _sanitize_output(proc.stderr, cfg),
                "duration_ms": duration_ms,
                "executed_at": executed_at,
                "actually_executed": True,
            }
        except subprocess.TimeoutExpired:
            return {
                "runner_profile": runner_profile,
                "command": " ".join(cmd),
                "applied_patch_files": applied_files,
                "status": "error",
                "exit_code": None,
                "stdout": "",
                "stderr": f"Test execution timed out after {timeout_seconds} seconds.",
                "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "executed_at": executed_at,
                "actually_executed": True,
            }
