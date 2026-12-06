"""Incremental repository update detection and transaction-safe delta synchronization."""

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
import logging
import re
import uuid

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.database.session import AsyncSessionLocal
from app.embeddings.base import EmbeddingConfigError, EmbeddingGenerationError, EmbeddingProvider
from app.embeddings.openai_embedder import (
    compute_chunk_content_hash,
    generate_embeddings_for_version,
)
from app.ingestion.file_discovery import DiscoveredFile, discover_repository_files
from app.ingestion.git_cloner import GitCloneError, temporary_git_clone
from app.ingestion.github_client import (
    GitHubCommitInfo,
    GitHubCompareDiff,
    GitHubMetadataError,
    compare_commits,
    fetch_latest_commit,
)
from app.ingestion.index_persistence import (
    STRUCTURAL_SYMBOL_TYPES,
    persist_chunks_for_files,
    persist_parsed_dependencies,
    persist_parsed_symbols,
)
from app.models.enums import DependencyType, SyncStatus, VersionStatus
from app.models.repository import (
    CodeChunk,
    Dependency,
    Embedding,
    IndexedFile,
    Repository,
    RepositoryVersion,
    Symbol,
)
from app.models.sync import RepositorySyncEvent
from app.parsing.base import ParsedDependency
from app.parsing.registry import parse_source_file, resolve_dependency_target
from app.retrieval.bm25_retriever import invalidate_bm25_cache

logger = logging.getLogger(__name__)

_ACTIVE_SYNC_TASKS: set[asyncio.Task[None]] = set()
_REPO_SYNC_LOCKS: dict[tuple[int, uuid.UUID], asyncio.Lock] = {}
_TOKEN_REDACT_RE = re.compile(r"(AIza|ghp_|github_pat_|sk-|Bearer\s+)[A-Za-z0-9_.-]+", re.IGNORECASE)


def _get_repo_sync_lock(repository_id: uuid.UUID) -> asyncio.Lock:
    """Return a per-event-loop lock serializing incremental sync jobs per repository."""
    key = (id(asyncio.get_running_loop()), repository_id)
    lock = _REPO_SYNC_LOCKS.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _REPO_SYNC_LOCKS[key] = lock
    return lock


def _sanitize_error(message: str) -> str:
    cleaned = _TOKEN_REDACT_RE.sub(r"\1[REDACTED]", message)
    return cleaned[:800]


@dataclass(frozen=True, slots=True)
class SnapshotDiff:
    """File-level delta between previous indexed snapshot and current repository tree."""

    added_files: list[str] = field(default_factory=list)
    modified_files: list[str] = field(default_factory=list)
    deleted_files: list[str] = field(default_factory=list)
    renamed_files: list[dict[str, str]] = field(default_factory=list)
    unchanged_files: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class UpdateCheckResult:
    """Result of checking GitHub for new commits on the tracked default branch."""

    repository_id: uuid.UUID
    branch: str
    indexed_commit_sha: str | None
    remote_commit_sha: str
    has_updates: bool
    checked_at: datetime
    remote_commit: GitHubCommitInfo
    added_files: list[str] = field(default_factory=list)
    modified_files: list[str] = field(default_factory=list)
    deleted_files: list[str] = field(default_factory=list)
    renamed_files: list[dict[str, str]] = field(default_factory=list)
    commits: list[GitHubCommitInfo] = field(default_factory=list)
    total_commits_ahead: int = 0
    compare_note: str | None = None


def compute_snapshot_diff(
    prev_files_by_path: dict[str, IndexedFile],
    curr_files_by_path: dict[str, DiscoveredFile],
    compare_hint: GitHubCompareDiff | None = None,
) -> SnapshotDiff:
    """Classify added, modified, deleted, renamed, and unchanged files accurately."""
    renamed: list[dict[str, str]] = []
    renamed_old: set[str] = set()
    renamed_new: set[str] = set()

    # 1. Honor explicit rename hints from GitHub Compare API where both paths exist
    if compare_hint is not None:
        for item in compare_hint.renamed_files:
            if (
                item.old_path in prev_files_by_path
                and item.new_path in curr_files_by_path
                and item.old_path != item.new_path
                and item.old_path not in renamed_old
                and item.new_path not in renamed_new
            ):
                renamed.append({"old_path": item.old_path, "new_path": item.new_path})
                renamed_old.add(item.old_path)
                renamed_new.add(item.new_path)

    # 2. Match remaining removed vs added paths sharing identical SHA-256 hashes as renames
    unmatched_prev = sorted(
        p for p in prev_files_by_path if p not in curr_files_by_path and p not in renamed_old
    )
    unmatched_curr = sorted(
        p for p in curr_files_by_path if p not in prev_files_by_path and p not in renamed_new
    )
    curr_by_sha: dict[str, list[str]] = {}
    for p in unmatched_curr:
        curr_by_sha.setdefault(curr_files_by_path[p].sha256, []).append(p)

    for old_p in unmatched_prev:
        old_sha = prev_files_by_path[old_p].sha256
        candidates = curr_by_sha.get(old_sha)
        if candidates:
            new_p = candidates.pop(0)
            renamed.append({"old_path": old_p, "new_path": new_p})
            renamed_old.add(old_p)
            renamed_new.add(new_p)

    deleted = sorted(
        p for p in prev_files_by_path if p not in curr_files_by_path and p not in renamed_old
    )
    added = sorted(
        p for p in curr_files_by_path if p not in prev_files_by_path and p not in renamed_new
    )

    unchanged: list[str] = []
    modified: list[str] = []
    for path in sorted(curr_files_by_path):
        if path in renamed_new or path not in prev_files_by_path:
            continue
        if prev_files_by_path[path].sha256 == curr_files_by_path[path].sha256:
            unchanged.append(path)
        else:
            modified.append(path)

    return SnapshotDiff(
        added_files=added,
        modified_files=modified,
        deleted_files=deleted,
        renamed_files=renamed,
        unchanged_files=unchanged,
    )


async def check_repository_updates(
    repo: Repository,
    db: AsyncSession,
    settings: Settings | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> UpdateCheckResult:
    """Query GitHub for the latest commit on repo.default_branch and diff against indexed commit."""
    cfg = settings or get_settings()
    indexed_sha: str | None = None
    if repo.active_version_id is not None:
        active_ver = await db.scalar(
            select(RepositoryVersion).where(RepositoryVersion.id == repo.active_version_id)
        )
        if active_ver is not None:
            indexed_sha = active_ver.commit_sha

    latest_commit = await fetch_latest_commit(
        owner=repo.owner,
        name=repo.name,
        branch=repo.default_branch,
        settings=cfg,
        http_client=http_client,
    )
    now = datetime.now(timezone.utc)
    repo.remote_head_sha = latest_commit.sha
    repo.remote_checked_at = now
    await db.commit()

    has_updates = bool(latest_commit.sha and latest_commit.sha != indexed_sha)
    if not has_updates or not indexed_sha:
        return UpdateCheckResult(
            repository_id=repo.id,
            branch=repo.default_branch,
            indexed_commit_sha=indexed_sha,
            remote_commit_sha=latest_commit.sha,
            has_updates=has_updates,
            checked_at=now,
            remote_commit=latest_commit,
            commits=[latest_commit] if has_updates else [],
            total_commits_ahead=1 if has_updates else 0,
        )

    compare_note: str | None = None
    try:
        diff = await compare_commits(
            owner=repo.owner,
            name=repo.name,
            base_sha=indexed_sha,
            head_sha=latest_commit.sha,
            settings=cfg,
            http_client=http_client,
        )
        return UpdateCheckResult(
            repository_id=repo.id,
            branch=repo.default_branch,
            indexed_commit_sha=indexed_sha,
            remote_commit_sha=latest_commit.sha,
            has_updates=True,
            checked_at=now,
            remote_commit=latest_commit,
            added_files=diff.added_files,
            modified_files=diff.modified_files,
            deleted_files=diff.deleted_files,
            renamed_files=[
                {"old_path": r.old_path, "new_path": r.new_path} for r in diff.renamed_files
            ],
            commits=diff.commits or [latest_commit],
            total_commits_ahead=diff.total_commits,
        )
    except GitHubMetadataError as exc:
        compare_note = str(exc)
        return UpdateCheckResult(
            repository_id=repo.id,
            branch=repo.default_branch,
            indexed_commit_sha=indexed_sha,
            remote_commit_sha=latest_commit.sha,
            has_updates=True,
            checked_at=now,
            remote_commit=latest_commit,
            commits=[latest_commit],
            total_commits_ahead=1,
            compare_note=compare_note,
        )


def schedule_incremental_sync(
    repository_id: uuid.UUID,
    sync_event_id: uuid.UUID,
    clone_url_override: str | None = None,
    force: bool = False,
) -> asyncio.Task[None]:
    """Schedule incremental repository synchronization as a managed background task."""
    task = asyncio.create_task(
        run_incremental_sync_job(
            repository_id=repository_id,
            sync_event_id=sync_event_id,
            clone_url_override=clone_url_override,
            force=force,
        )
    )
    _ACTIVE_SYNC_TASKS.add(task)
    task.add_done_callback(_ACTIVE_SYNC_TASKS.discard)
    return task


async def _fail_sync_event(
    db: AsyncSession,
    sync_event_id: uuid.UUID,
    message: str,
) -> None:
    await db.rollback()
    ev = await db.scalar(
        select(RepositorySyncEvent).where(RepositorySyncEvent.id == sync_event_id)
    )
    if ev is not None:
        ev.status = SyncStatus.FAILED
        ev.error_message = _sanitize_error(message)
        ev.completed_at = datetime.now(timezone.utc)
        await db.commit()


def _format_change_summary(
    diff: SnapshotDiff,
    reused_chunks: int,
    created_chunks: int,
    reused_embeddings: int,
) -> str:
    return (
        f"{len(diff.added_files)} added, {len(diff.modified_files)} modified, "
        f"{len(diff.deleted_files)} deleted, {len(diff.renamed_files)} renamed "
        f"({len(diff.unchanged_files)} unchanged files reused, "
        f"{reused_chunks} chunks reused, {created_chunks} chunks updated, "
        f"{reused_embeddings} embeddings reused)."
    )


async def run_incremental_sync_job(
    repository_id: uuid.UUID,
    sync_event_id: uuid.UUID,
    settings: Settings | None = None,
    clone_url_override: str | None = None,
    force: bool = False,
    embedder: EmbeddingProvider | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> None:
    """Execute transaction-safe incremental sync: clone, diff, reparse changed files only, reuse chunks/embeddings."""
    cfg = settings or get_settings()

    async with _get_repo_sync_lock(repository_id):
        await _execute_incremental_sync_locked(
            repository_id=repository_id,
            sync_event_id=sync_event_id,
            cfg=cfg,
            clone_url_override=clone_url_override,
            force=force,
            embedder=embedder,
            http_client=http_client,
        )


async def _execute_incremental_sync_locked(
    repository_id: uuid.UUID,
    sync_event_id: uuid.UUID,
    cfg: Settings,
    clone_url_override: str | None = None,
    force: bool = False,
    embedder: EmbeddingProvider | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> None:
    async with AsyncSessionLocal() as db:
        repo = await db.scalar(select(Repository).where(Repository.id == repository_id))
        sync_event = await db.scalar(
            select(RepositorySyncEvent).where(RepositorySyncEvent.id == sync_event_id)
        )
        if repo is None or sync_event is None:
            logger.warning(
                "Incremental sync aborted: repository %s or sync_event %s not found.",
                repository_id,
                sync_event_id,
            )
            return

        base_version: RepositoryVersion | None = None
        if repo.active_version_id is not None:
            candidate_base = await db.scalar(
                select(RepositoryVersion).where(RepositoryVersion.id == repo.active_version_id)
            )
            if candidate_base is not None and candidate_base.status in {
                VersionStatus.COMPLETED,
                VersionStatus.READY,
            }:
                base_version = candidate_base

        from_commit_sha = base_version.commit_sha if base_version is not None else sync_event.from_commit_sha

        try:
            sync_event.status = SyncStatus.IN_PROGRESS
            sync_event.progress_pct = 10
            sync_event.error_message = None
            sync_event.from_commit_sha = from_commit_sha
            await db.commit()

            clone_target = clone_url_override or repo.url
            async with temporary_git_clone(
                clone_url=clone_target,
                branch=repo.default_branch,
                storage_root=cfg.repo_storage_dir,
                timeout_seconds=cfg.clone_timeout_seconds,
                max_repo_size_mb=cfg.max_repo_size_mb,
            ) as cloned:
                now = datetime.now(timezone.utc)
                repo.remote_head_sha = cloned.commit_sha
                repo.remote_checked_at = now
                sync_event.to_commit_sha = cloned.commit_sha
                if cloned.commit_message and not sync_event.commit_message:
                    sync_event.commit_message = cloned.commit_message
                if cloned.commit_author and not sync_event.commit_author:
                    sync_event.commit_author = cloned.commit_author

                # Short-circuit if repository is already indexed at this exact commit SHA
                if base_version is not None and cloned.commit_sha == base_version.commit_sha and not force:
                    sync_event.version_id = base_version.id
                    sync_event.status = SyncStatus.COMPLETED
                    sync_event.progress_pct = 100
                    sync_event.change_summary = (
                        f"Repository already up to date at commit {cloned.commit_sha[:8]}."
                    )
                    sync_event.stats_json = {"up_to_date": True}
                    sync_event.completed_at = now
                    await db.commit()
                    return

                existing_same_commit = await db.scalar(
                    select(RepositoryVersion).where(
                        RepositoryVersion.repository_id == repo.id,
                        RepositoryVersion.commit_sha == cloned.commit_sha,
                    )
                )
                if (
                    existing_same_commit is not None
                    and existing_same_commit.status in {VersionStatus.COMPLETED, VersionStatus.READY}
                    and not force
                ):
                    repo.active_version_id = existing_same_commit.id
                    sync_event.version_id = existing_same_commit.id
                    sync_event.status = SyncStatus.COMPLETED
                    sync_event.progress_pct = 100
                    sync_event.change_summary = (
                        f"Switched active snapshot to already indexed commit {cloned.commit_sha[:8]}."
                    )
                    sync_event.stats_json = {"up_to_date": True, "reused_version": True}
                    sync_event.completed_at = now
                    await db.commit()
                    return

                sync_event.progress_pct = 30
                await db.commit()

                # Discover filtered files at cloned HEAD
                discovery = await asyncio.to_thread(
                    discover_repository_files,
                    cloned.local_path,
                    cfg.max_file_size_bytes,
                )
                if not discovery.files:
                    raise ValueError(
                        "No indexable source files found after applying ignore, binary, size, and secret filters."
                    )

                curr_files_by_path = {f.relative_path: f for f in discovery.files}

                # Optional GitHub compare hints for rename detection on remote repos
                compare_hint: GitHubCompareDiff | None = None
                if (
                    clone_url_override is None
                    and base_version is not None
                    and base_version.commit_sha != cloned.commit_sha
                ):
                    try:
                        compare_hint = await compare_commits(
                            owner=repo.owner,
                            name=repo.name,
                            base_sha=base_version.commit_sha,
                            head_sha=cloned.commit_sha,
                            settings=cfg,
                            http_client=http_client,
                        )
                    except Exception as exc:  # noqa: BLE001
                        logger.debug(
                            "GitHub compare unavailable for %s/%s (%s); using SHA-256 diff.",
                            repo.owner,
                            repo.name,
                            type(exc).__name__,
                        )

                prev_files_by_path: dict[str, IndexedFile] = {}
                if base_version is not None:
                    prev_rows = (
                        await db.scalars(
                            select(IndexedFile).where(IndexedFile.version_id == base_version.id)
                        )
                    ).all()
                    prev_files_by_path = {row.file_path: row for row in prev_rows}

                diff = compute_snapshot_diff(
                    prev_files_by_path=prev_files_by_path,
                    curr_files_by_path=curr_files_by_path,
                    compare_hint=compare_hint,
                )

                sync_event.progress_pct = 50
                sync_event.added_files = diff.added_files
                sync_event.modified_files = diff.modified_files
                sync_event.deleted_files = diff.deleted_files
                sync_event.renamed_files = diff.renamed_files
                await db.commit()

                # Parse ONLY added, modified, and renamed-to files
                renamed_new_paths = {r["new_path"] for r in diff.renamed_files}
                changed_paths = sorted(
                    set(diff.added_files) | set(diff.modified_files) | renamed_new_paths
                )
                changed_discovered = [curr_files_by_path[p] for p in changed_paths]
                changed_parse_results = await asyncio.to_thread(
                    lambda: [
                        parse_source_file(f.relative_path, f.language, f.content)
                        for f in changed_discovered
                    ]
                )

                sync_event.progress_pct = 70
                await db.commit()

                # Reload prev state & begin atomic version creation transaction (commit only at end)
                if (
                    existing_same_commit is not None
                    and (
                        existing_same_commit.status not in {VersionStatus.COMPLETED, VersionStatus.READY}
                        or (force and base_version is not None and existing_same_commit.id != base_version.id)
                    )
                ):
                    await db.delete(existing_same_commit)
                    await db.flush()

                # If force=True on exact same active commit SHA, avoid violating uq_repo_version_commit
                if (
                    existing_same_commit is not None
                    and base_version is not None
                    and existing_same_commit.id == base_version.id
                ):
                    sync_event.version_id = base_version.id
                    sync_event.status = SyncStatus.COMPLETED
                    sync_event.progress_pct = 100
                    sync_event.change_summary = (
                        f"Repository already indexed at commit {cloned.commit_sha[:8]}."
                    )
                    sync_event.stats_json = {"up_to_date": True}
                    sync_event.completed_at = datetime.now(timezone.utc)
                    await db.commit()
                    return

                new_version = RepositoryVersion(
                    repository_id=repo.id,
                    commit_sha=cloned.commit_sha,
                    status=VersionStatus.INDEXING,
                    progress_pct=80,
                    languages_json=discovery.languages,
                )
                db.add(new_version)
                await db.flush()

                file_id_by_path: dict[str, uuid.UUID] = {}
                unchanged_old_to_new_fid: dict[uuid.UUID, uuid.UUID] = {}
                unchanged_new_fid_to_path: dict[uuid.UUID, str] = {}

                # Stage IndexedFile rows (reused unchanged + newly discovered changed)
                for path in diff.unchanged_files:
                    old_f = prev_files_by_path[path]
                    new_f = IndexedFile(
                        version_id=new_version.id,
                        file_path=old_f.file_path,
                        language=old_f.language,
                        sha256=old_f.sha256,
                        size_bytes=old_f.size_bytes,
                        line_count=old_f.line_count,
                        content=old_f.content,
                        is_important=old_f.is_important,
                    )
                    db.add(new_f)
                    await db.flush()
                    file_id_by_path[path] = new_f.id
                    unchanged_old_to_new_fid[old_f.id] = new_f.id
                    unchanged_new_fid_to_path[new_f.id] = path

                for disc_file in changed_discovered:
                    new_f = IndexedFile(
                        version_id=new_version.id,
                        file_path=disc_file.relative_path,
                        language=disc_file.language,
                        sha256=disc_file.sha256,
                        size_bytes=disc_file.size_bytes,
                        line_count=disc_file.line_count,
                        content=disc_file.content,
                        is_important=disc_file.is_important,
                    )
                    db.add(new_f)
                    await db.flush()
                    file_id_by_path[disc_file.relative_path] = new_f.id

                # Stage Symbols: reuse unchanged files' symbols + insert newly parsed symbols
                symbol_id_by_qname: dict[str, tuple[uuid.UUID, uuid.UUID]] = {}
                symbol_id_by_short_name: dict[str, list[tuple[uuid.UUID, uuid.UUID]]] = {}
                old_sym_to_new: dict[uuid.UUID, tuple[uuid.UUID, uuid.UUID]] = {}
                file_package_by_old_fid: dict[uuid.UUID, str] = {}
                symbols_reused = 0

                if base_version is not None and unchanged_old_to_new_fid:
                    old_unchanged_fids = set(unchanged_old_to_new_fid.keys())
                    old_syms = (
                        await db.scalars(
                            select(Symbol).where(
                                Symbol.version_id == base_version.id,
                                Symbol.file_id.in_(old_unchanged_fids),
                            )
                        )
                    ).all()

                    pending_old_children: list[Symbol] = []
                    for old_s in old_syms:
                        if old_s.parent_symbol_id is None:
                            new_fid = unchanged_old_to_new_fid[old_s.file_id]
                            src_path = unchanged_new_fid_to_path[new_fid]
                            if (
                                prev_files_by_path[src_path].language == "java"
                                and "::" not in old_s.qualified_name
                                and "." in old_s.qualified_name
                                and old_s.file_id not in file_package_by_old_fid
                            ):
                                file_package_by_old_fid[old_s.file_id] = old_s.qualified_name.rsplit(".", 1)[0]
                            new_s = Symbol(
                                version_id=new_version.id,
                                file_id=new_fid,
                                name=old_s.name,
                                qualified_name=old_s.qualified_name,
                                symbol_type=old_s.symbol_type,
                                annotations=list(old_s.annotations or []),
                                signature=old_s.signature,
                                start_line=old_s.start_line,
                                end_line=old_s.end_line,
                                parent_symbol_id=None,
                            )
                            db.add(new_s)
                            await db.flush()
                            old_sym_to_new[old_s.id] = (new_fid, new_s.id)
                            symbol_id_by_qname[old_s.qualified_name] = (new_fid, new_s.id)
                            if old_s.symbol_type in STRUCTURAL_SYMBOL_TYPES:
                                symbol_id_by_short_name.setdefault(old_s.name, []).append(
                                    (new_fid, new_s.id)
                                )
                            symbols_reused += 1
                        else:
                            pending_old_children.append(old_s)

                    for old_s in pending_old_children:
                        new_fid = unchanged_old_to_new_fid[old_s.file_id]
                        parent_mapped = (
                            old_sym_to_new.get(old_s.parent_symbol_id)
                            if old_s.parent_symbol_id
                            else None
                        )
                        new_s = Symbol(
                            version_id=new_version.id,
                            file_id=new_fid,
                            name=old_s.name,
                            qualified_name=old_s.qualified_name,
                            symbol_type=old_s.symbol_type,
                            annotations=list(old_s.annotations or []),
                            signature=old_s.signature,
                            start_line=old_s.start_line,
                            end_line=old_s.end_line,
                            parent_symbol_id=parent_mapped[1] if parent_mapped else None,
                        )
                        db.add(new_s)
                        await db.flush()
                        old_sym_to_new[old_s.id] = (new_fid, new_s.id)
                        symbol_id_by_qname[old_s.qualified_name] = (new_fid, new_s.id)
                        if old_s.symbol_type in STRUCTURAL_SYMBOL_TYPES:
                            symbol_id_by_short_name.setdefault(old_s.name, []).append(
                                (new_fid, new_s.id)
                            )
                        symbols_reused += 1

                symbols_updated = await persist_parsed_symbols(
                    db=db,
                    version_id=new_version.id,
                    parse_results=changed_parse_results,
                    file_id_by_path=file_id_by_path,
                    symbol_id_by_qname=symbol_id_by_qname,
                    symbol_id_by_short_name=symbol_id_by_short_name,
                )

                # Stage Dependencies: re-resolve unchanged files' deps against updated symbol maps + insert changed deps
                dep_count = 0
                if base_version is not None and unchanged_old_to_new_fid:
                    old_unchanged_fids = set(unchanged_old_to_new_fid.keys())
                    old_deps = (
                        await db.scalars(
                            select(Dependency).where(
                                Dependency.version_id == base_version.id,
                                Dependency.source_file_id.in_(old_unchanged_fids),
                            )
                        )
                    ).all()
                    imports_by_old_fid: dict[uuid.UUID, list[str]] = {}
                    for od in old_deps:
                        if od.dependency_type == DependencyType.IMPORT:
                            imports_by_old_fid.setdefault(od.source_file_id, []).append(od.target_name)

                    for od in old_deps:
                        new_src_fid = unchanged_old_to_new_fid[od.source_file_id]
                        new_src_path = unchanged_new_fid_to_path[new_src_fid]
                        new_src_sym = (
                            old_sym_to_new.get(od.source_symbol_id)
                            if od.source_symbol_id
                            else None
                        )
                        target_fid, target_sid = resolve_dependency_target(
                            source_file_path=new_src_path,
                            dep=ParsedDependency(
                                target_name=od.target_name,
                                dependency_type=od.dependency_type,
                                evidence_line=od.evidence_line,
                                confidence=od.confidence,
                            ),
                            file_id_by_path=file_id_by_path,
                            symbol_id_by_qname=symbol_id_by_qname,
                            symbol_id_by_short_name=symbol_id_by_short_name,
                            source_package=file_package_by_old_fid.get(od.source_file_id),
                            source_imports=imports_by_old_fid.get(od.source_file_id),
                        )
                        if target_fid == new_src_fid:
                            continue
                        db.add(
                            Dependency(
                                version_id=new_version.id,
                                source_file_id=new_src_fid,
                                source_symbol_id=new_src_sym[1] if new_src_sym else None,
                                target_file_id=target_fid,
                                target_symbol_id=target_sid,
                                target_name=od.target_name,
                                dependency_type=od.dependency_type,
                                confidence=od.confidence,
                                evidence_line=od.evidence_line,
                            )
                        )
                        dep_count += 1

                dep_count += persist_parsed_dependencies(
                    db=db,
                    version_id=new_version.id,
                    parse_results=changed_parse_results,
                    file_id_by_path=file_id_by_path,
                    symbol_id_by_qname=symbol_id_by_qname,
                    symbol_id_by_short_name=symbol_id_by_short_name,
                )

                # Stage CodeChunks & reuse Embeddings for unchanged chunks
                chunks_reused = 0
                embeddings_reused = 0
                if base_version is not None and unchanged_old_to_new_fid:
                    old_unchanged_fids = set(unchanged_old_to_new_fid.keys())
                    old_chunks = (
                        await db.scalars(
                            select(CodeChunk).where(
                                CodeChunk.version_id == base_version.id,
                                CodeChunk.file_id.in_(old_unchanged_fids),
                            )
                        )
                    ).all()
                    old_chunk_ids = [c.id for c in old_chunks]
                    old_emb_by_chunk: dict[uuid.UUID, Embedding] = {}
                    if old_chunk_ids:
                        old_embs = (
                            await db.scalars(
                                select(Embedding).where(Embedding.chunk_id.in_(old_chunk_ids))
                            )
                        ).all()
                        old_emb_by_chunk = {e.chunk_id: e for e in old_embs}

                    for old_c in old_chunks:
                        new_fid = unchanged_old_to_new_fid[old_c.file_id]
                        new_sym = (
                            old_sym_to_new.get(old_c.symbol_id)
                            if old_c.symbol_id
                            else None
                        )
                        ch_hash = old_c.content_hash or compute_chunk_content_hash(
                            old_c.file_path, old_c.symbol_name, old_c.content
                        )
                        new_c = CodeChunk(
                            version_id=new_version.id,
                            file_id=new_fid,
                            symbol_id=new_sym[1] if new_sym else None,
                            chunk_index=old_c.chunk_index,
                            language=old_c.language,
                            file_path=old_c.file_path,
                            symbol_name=old_c.symbol_name,
                            chunk_type=old_c.chunk_type,
                            start_line=old_c.start_line,
                            end_line=old_c.end_line,
                            content=old_c.content,
                            content_hash=ch_hash,
                            token_count=old_c.token_count,
                            metadata_json=dict(old_c.metadata_json or {}),
                        )
                        db.add(new_c)
                        await db.flush()
                        chunks_reused += 1

                        old_emb = old_emb_by_chunk.get(old_c.id)
                        if old_emb is not None:
                            db.add(
                                Embedding(
                                    chunk_id=new_c.id,
                                    version_id=new_version.id,
                                    model_name=old_emb.model_name,
                                    embedding=list(old_emb.embedding),
                                )
                            )
                            embeddings_reused += 1

                created_chunks = persist_chunks_for_files(
                    db=db,
                    version_id=new_version.id,
                    files_and_parsed=list(zip(changed_discovered, changed_parse_results)),
                    file_id_by_path=file_id_by_path,
                    symbol_id_by_qname=symbol_id_by_qname,
                )
                chunks_created = len(created_chunks)
                await db.flush()

                # Reuse cached embeddings for unchanged content hashes in modified files too (scoped to this repository)
                if created_chunks:
                    needed_hashes = {c.content_hash for c in created_chunks if c.content_hash}
                    active_embed_model = (
                        getattr(embedder, "model_name", None) or cfg.resolved_embedding_model
                    )
                    if needed_hashes:
                        cached_rows = (
                            await db.execute(
                                select(CodeChunk.content_hash, Embedding.model_name, Embedding.embedding)
                                .join(Embedding, Embedding.chunk_id == CodeChunk.id)
                                .join(RepositoryVersion, RepositoryVersion.id == CodeChunk.version_id)
                                .where(
                                    RepositoryVersion.repository_id == repo.id,
                                    CodeChunk.content_hash.in_(needed_hashes),
                                    Embedding.model_name == active_embed_model,
                                )
                            )
                        ).all()
                        cached_map: dict[str, tuple[str, list[float]]] = {}
                        for c_hash, m_name, vec in cached_rows:
                            if c_hash and c_hash not in cached_map:
                                cached_map[c_hash] = (m_name, list(vec))
                        for ch_row in created_chunks:
                            cached = cached_map.get(ch_row.content_hash or "")
                            if cached is not None and len(cached[1]) == cfg.embedding_dimensions:
                                db.add(
                                    Embedding(
                                        chunk_id=ch_row.id,
                                        version_id=new_version.id,
                                        model_name=cached[0],
                                        embedding=cached[1],
                                    )
                                )
                                embeddings_reused += 1
                        await db.flush()

                # Generate embeddings for genuinely new/modified chunks if embedding provider or injected embedder is ready
                embeddings_status = "skipped_missing_api_key"
                chunks_embedded = 0
                if (cfg.embedding_configured or embedder is not None) and chunks_created > 0:
                    try:
                        async with db.begin_nested():
                            emb_summary = await generate_embeddings_for_version(
                                version_id=new_version.id,
                                db=db,
                                settings=cfg,
                                embedder=embedder,
                                commit=False,
                            )
                        embeddings_status = "completed"
                        chunks_embedded = emb_summary.newly_embedded
                    except (EmbeddingConfigError, EmbeddingGenerationError) as emb_exc:
                        embeddings_status = f"failed: {_sanitize_error(str(emb_exc))}"
                        logger.warning(
                            "Incremental embedding stage skipped for %s/%s: %s",
                            repo.owner,
                            repo.name,
                            embeddings_status,
                        )
                elif embeddings_reused > 0:
                    embeddings_status = "reused_from_cache"

                total_chunks = chunks_reused + chunks_created
                total_symbols = len(symbol_id_by_qname)
                warnings = [w for pr in changed_parse_results for w in pr.warnings]
                completed_ts = datetime.now(timezone.utc)

                new_version.status = VersionStatus.COMPLETED
                new_version.progress_pct = 100
                new_version.indexed_at = completed_ts
                new_version.stats_json = {
                    "incremental": base_version is not None,
                    "from_commit_sha": from_commit_sha,
                    "files_indexed": len(discovery.files),
                    "files_reused": len(diff.unchanged_files),
                    "files_reprocessed": len(changed_discovered),
                    "added_count": len(diff.added_files),
                    "modified_count": len(diff.modified_files),
                    "deleted_count": len(diff.deleted_files),
                    "renamed_count": len(diff.renamed_files),
                    "symbols_extracted": total_symbols,
                    "symbols_reused": symbols_reused,
                    "symbols_updated": symbols_updated,
                    "dependencies_extracted": dep_count,
                    "chunks_created": total_chunks,
                    "chunks_reused": chunks_reused,
                    "chunks_updated": chunks_created,
                    "embeddings_status": embeddings_status,
                    "chunks_embedded": chunks_embedded,
                    "embeddings_reused": embeddings_reused,
                    "repo_size_bytes": cloned.size_bytes,
                    "parse_warnings_count": len(warnings),
                    "parse_warnings": warnings[:25],
                }
                repo.active_version_id = new_version.id

                summary_text = _format_change_summary(
                    diff=diff,
                    reused_chunks=chunks_reused,
                    created_chunks=chunks_created,
                    reused_embeddings=embeddings_reused,
                )
                sync_event.version_id = new_version.id
                sync_event.status = SyncStatus.COMPLETED
                sync_event.progress_pct = 100
                sync_event.change_summary = summary_text
                sync_event.stats_json = dict(new_version.stats_json)
                sync_event.completed_at = completed_ts

                await db.commit()
                invalidate_bm25_cache(new_version.id)
                if base_version is not None:
                    invalidate_bm25_cache(base_version.id)

                logger.info(
                    "Incremental sync completed for %s/%s (%s -> %s): %s",
                    repo.owner,
                    repo.name,
                    (from_commit_sha or "init")[:8],
                    cloned.commit_sha[:8],
                    summary_text,
                )

        except (GitHubMetadataError, GitCloneError, ValueError) as exc:
            await _fail_sync_event(db, sync_event_id, str(exc))
            logger.warning(
                "Incremental sync failed for repo %s: %s",
                repository_id,
                _sanitize_error(str(exc)),
            )
        except Exception as exc:  # noqa: BLE001
            await _fail_sync_event(
                db,
                sync_event_id,
                f"Unexpected synchronization error ({type(exc).__name__}): {exc}",
            )
            logger.exception("Unexpected error during incremental sync of repo %s", repository_id)
