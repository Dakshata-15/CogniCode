"""Safe Git shallow cloning, commit SHA extraction, size checks, and cleanup."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
import logging
from pathlib import Path
import shutil
import subprocess
import tempfile
from typing import AsyncIterator

logger = logging.getLogger(__name__)


class GitCloneError(RuntimeError):
    """Raised when shallow cloning or repository size/timeout enforcement fails."""


@dataclass(frozen=True, slots=True)
class ClonedRepository:
    """Result of a temporary shallow clone."""

    local_path: Path
    commit_sha: str
    branch: str
    size_bytes: int
    commit_message: str | None = None
    commit_author: str | None = None


def _run_git_sync(args: list[str], cwd: Path | None, timeout_seconds: int) -> subprocess.CompletedProcess[str]:
    env = {"GIT_TERMINAL_PROMPT": "0", "PATH": ""}
    import os

    full_env = os.environ.copy()
    full_env.update({"GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "echo"})
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd) if cwd else None,
        env=full_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_seconds,
        shell=False,
    )


def _directory_size_excluding_git(root: Path) -> int:
    total = 0
    for path in root.rglob("*"):
        if ".git" in path.parts:
            continue
        if path.is_file() and not path.is_symlink():
            try:
                total += path.stat().st_size
            except OSError:
                continue
    return total


def _clone_repo_sync(
    clone_url: str,
    branch: str | None,
    storage_root: Path,
    timeout_seconds: int,
    max_repo_size_mb: int,
) -> tuple[Path, ClonedRepository]:
    storage_root.mkdir(parents=True, exist_ok=True)
    temp_dir = Path(tempfile.mkdtemp(prefix="cognicode_clone_", dir=str(storage_root))).resolve()
    target_dir = temp_dir / "repo"

    base_args = [
        "clone",
        "--depth",
        "1",
        "--no-tags",
        "-c",
        "core.hooksPath=/dev/null",
        "-c",
        "core.symlinks=false",
    ]
    if branch:
        base_args.extend(["--branch", branch])
    base_args.extend(["--", clone_url, str(target_dir)])

    try:
        proc = _run_git_sync(base_args, cwd=None, timeout_seconds=timeout_seconds)
        if proc.returncode != 0 and branch:
            # Retry default HEAD without --branch in case user supplied a stale default branch
            shutil.rmtree(target_dir, ignore_errors=True)
            fallback_args = [
                "clone",
                "--depth",
                "1",
                "--no-tags",
                "-c",
                "core.hooksPath=/dev/null",
                "-c",
                "core.symlinks=false",
                "--",
                clone_url,
                str(target_dir),
            ]
            proc = _run_git_sync(fallback_args, cwd=None, timeout_seconds=timeout_seconds)

        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "Unknown git clone failure").strip()
            # Avoid returning huge verbose output
            raise GitCloneError(f"Git clone failed: {err[:400]}")

        sha_proc = _run_git_sync(["rev-parse", "HEAD"], cwd=target_dir, timeout_seconds=15)
        if sha_proc.returncode != 0:
            raise GitCloneError("Failed to determine cloned commit SHA.")
        commit_sha = sha_proc.stdout.strip()

        branch_proc = _run_git_sync(
            ["rev-parse", "--abbrev-ref", "HEAD"], cwd=target_dir, timeout_seconds=15
        )
        resolved_branch = (branch_proc.stdout.strip() if branch_proc.returncode == 0 else "") or (
            branch or "main"
        )

        meta_proc = _run_git_sync(
            ["log", "-1", "--format=%s%x1f%an"], cwd=target_dir, timeout_seconds=15
        )
        commit_message: str | None = None
        commit_author: str | None = None
        if meta_proc.returncode == 0 and meta_proc.stdout.strip():
            parts = meta_proc.stdout.strip().split("\x1f", 1)
            commit_message = parts[0][:300] if parts[0] else None
            if len(parts) > 1 and parts[1]:
                commit_author = parts[1][:255]

        size_bytes = _directory_size_excluding_git(target_dir)
        max_bytes = max_repo_size_mb * 1024 * 1024
        if size_bytes > max_bytes:
            raise GitCloneError(
                f"Cloned repository working tree ({size_bytes // (1024 * 1024)} MB) exceeds {max_repo_size_mb} MB limit."
            )

        return temp_dir, ClonedRepository(
            local_path=target_dir,
            commit_sha=commit_sha,
            branch=resolved_branch,
            size_bytes=size_bytes,
            commit_message=commit_message,
            commit_author=commit_author,
        )
    except subprocess.TimeoutExpired as exc:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise GitCloneError(f"Git clone timed out after {timeout_seconds} seconds.") from exc
    except Exception:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise


@asynccontextmanager
async def temporary_git_clone(
    clone_url: str,
    branch: str | None,
    storage_root: Path,
    timeout_seconds: int = 120,
    max_repo_size_mb: int = 100,
) -> AsyncIterator[ClonedRepository]:
    """Shallow-clone a repository into a managed temp directory and always clean up."""
    temp_dir: Path | None = None
    try:
        temp_dir, cloned = await asyncio.to_thread(
            _clone_repo_sync,
            clone_url,
            branch,
            storage_root,
            timeout_seconds,
            max_repo_size_mb,
        )
        yield cloned
    finally:
        if temp_dir is not None:
            await asyncio.to_thread(shutil.rmtree, temp_dir, True)
            logger.debug("Cleaned temporary clone directory %s", temp_dir)
