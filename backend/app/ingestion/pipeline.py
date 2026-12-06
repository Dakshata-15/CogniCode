"""Observable, transactional background repository ingestion pipeline."""

import asyncio
from datetime import datetime, timezone
import logging
import re
import uuid

from sqlalchemy import delete, select

from app.chunking.ast_chunker import build_ast_chunks
from app.config import Settings, get_settings
from app.database.session import AsyncSessionLocal
from app.embeddings.openai_embedder import (
    EmbeddingConfigError,
    EmbeddingGenerationError,
    compute_chunk_content_hash,
    generate_embeddings_for_version,
)
from app.ingestion.file_discovery import discover_repository_files
from app.ingestion.git_cloner import GitCloneError, temporary_git_clone
from app.ingestion.github_client import GitHubMetadataError, fetch_repository_metadata
from app.models.enums import SymbolType, VersionStatus
from app.models.repository import (
    CodeChunk,
    Dependency,
    IndexedFile,
    Repository,
    RepositoryVersion,
    Symbol,
)
from app.parsing.registry import parse_source_file, resolve_dependency_target
from app.retrieval.bm25_retriever import invalidate_bm25_cache

logger = logging.getLogger(__name__)

_ACTIVE_TASKS: set[asyncio.Task[None]] = set()
_TOKEN_REDACT_RE = re.compile(r"(ghp_|github_pat_|sk-|Bearer\s+)[A-Za-z0-9_.-]+", re.IGNORECASE)


def _sanitize_error(message: str) -> str:
    cleaned = _TOKEN_REDACT_RE.sub(r"\1[REDACTED]", message)
    return cleaned[:800]


def schedule_ingestion(
    repository_id: uuid.UUID,
    version_id: uuid.UUID,
    clone_url_override: str | None = None,
) -> asyncio.Task[None]:
    """Schedule repository ingestion as an async background task."""
    task = asyncio.create_task(
        run_ingestion_job(
            repository_id=repository_id,
            version_id=version_id,
            clone_url_override=clone_url_override,
        )
    )
    _ACTIVE_TASKS.add(task)
    task.add_done_callback(_ACTIVE_TASKS.discard)
    return task


async def run_ingestion_job(
    repository_id: uuid.UUID,
    version_id: uuid.UUID,
    settings: Settings | None = None,
    clone_url_override: str | None = None,
) -> None:
    """Execute full Phase 2 ingestion: metadata, shallow clone, discovery, AST parsing, chunking, DB persistence."""
    cfg = settings or get_settings()

    async with AsyncSessionLocal() as db:
        repo = await db.scalar(select(Repository).where(Repository.id == repository_id))
        version = await db.scalar(
            select(RepositoryVersion).where(RepositoryVersion.id == version_id)
        )
        if repo is None or version is None:
            logger.warning("Ingestion aborted: repository %s or version %s missing.", repository_id, version_id)
            return

        try:
            # Stage 1: Cloning & metadata
            version.status = VersionStatus.CLONING
            version.progress_pct = 10
            version.error_message = None
            await db.commit()

            clone_target = clone_url_override or repo.url
            if clone_url_override is None:
                meta = await fetch_repository_metadata(repo.owner, repo.name, cfg)
                if meta is not None:
                    repo.description = meta.description
                    if not repo.default_branch:
                        repo.default_branch = meta.default_branch
                    await db.commit()

            async with temporary_git_clone(
                clone_url=clone_target,
                branch=repo.default_branch,
                storage_root=cfg.repo_storage_dir,
                timeout_seconds=cfg.clone_timeout_seconds,
                max_repo_size_mb=cfg.max_repo_size_mb,
            ) as cloned:
                if cloned.branch and cloned.branch != "HEAD":
                    repo.default_branch = cloned.branch

                # Handle duplicate commit_sha across versions for the same repository
                existing_same_commit = await db.scalar(
                    select(RepositoryVersion).where(
                        RepositoryVersion.repository_id == repo.id,
                        RepositoryVersion.commit_sha == cloned.commit_sha,
                        RepositoryVersion.id != version.id,
                    )
                )
                if existing_same_commit is not None:
                    if existing_same_commit.status in {
                        VersionStatus.COMPLETED,
                        VersionStatus.READY,
                    }:
                        repo.active_version_id = existing_same_commit.id
                        await db.delete(version)
                        await db.commit()
                        logger.info(
                            "Commit %s already indexed for %s/%s; reusing version %s.",
                            cloned.commit_sha[:8],
                            repo.owner,
                            repo.name,
                            existing_same_commit.id,
                        )
                        return
                    # Replace prior FAILED or incomplete attempt for the same commit
                    await db.delete(existing_same_commit)
                    await db.flush()

                version.commit_sha = cloned.commit_sha
                version.status = VersionStatus.DISCOVERING_FILES
                version.progress_pct = 30
                await db.commit()

                # Stage 2: File Discovery & Filtering
                discovery = await asyncio.to_thread(
                    discover_repository_files,
                    cloned.local_path,
                    cfg.max_file_size_bytes,
                )
                if not discovery.files:
                    raise ValueError(
                        "No indexable source files found after applying ignore, binary, size, and secret filters."
                    )

                # Stage 3: AST Parsing
                version.status = VersionStatus.PARSING
                version.progress_pct = 55
                version.languages_json = discovery.languages
                await db.commit()

                parse_results = await asyncio.to_thread(
                    lambda: [
                        parse_source_file(f.relative_path, f.language, f.content)
                        for f in discovery.files
                    ]
                )

                # Stage 4: Chunking & Transactional Persistence
                version.status = VersionStatus.INDEXING
                version.progress_pct = 80
                await db.commit()

                # Clear any stale partial records for this version before writing
                await db.execute(delete(CodeChunk).where(CodeChunk.version_id == version.id))
                await db.execute(delete(Dependency).where(Dependency.version_id == version.id))
                await db.execute(delete(Symbol).where(Symbol.version_id == version.id))
                await db.execute(delete(IndexedFile).where(IndexedFile.version_id == version.id))
                await db.flush()

                file_id_by_path: dict[str, uuid.UUID] = {}
                for disc_file in discovery.files:
                    file_row = IndexedFile(
                        version_id=version.id,
                        file_path=disc_file.relative_path,
                        language=disc_file.language,
                        sha256=disc_file.sha256,
                        size_bytes=disc_file.size_bytes,
                        line_count=disc_file.line_count,
                        content=disc_file.content,
                        is_important=disc_file.is_important,
                    )
                    db.add(file_row)
                    await db.flush()
                    file_id_by_path[disc_file.relative_path] = file_row.id

                # Insert symbols (top-level first, then nested children with parent_symbol_id)
                symbol_id_by_qname: dict[str, tuple[uuid.UUID, uuid.UUID]] = {}
                symbol_id_by_short_name: dict[str, list[tuple[uuid.UUID, uuid.UUID]]] = {}
                pending_children = []

                for parsed in parse_results:
                    fid = file_id_by_path[parsed.file_path]
                    for sym in parsed.symbols:
                        if sym.parent_qualified_name is None:
                            sym_row = Symbol(
                                version_id=version.id,
                                file_id=fid,
                                name=sym.name,
                                qualified_name=sym.qualified_name,
                                symbol_type=sym.symbol_type,
                                annotations=sym.annotations,
                                signature=sym.signature,
                                start_line=sym.start_line,
                                end_line=sym.end_line,
                                parent_symbol_id=None,
                            )
                            db.add(sym_row)
                            await db.flush()
                            symbol_id_by_qname[sym.qualified_name] = (fid, sym_row.id)
                            if sym.symbol_type in {
                                SymbolType.CLASS,
                                SymbolType.INTERFACE,
                                SymbolType.CONTROLLER,
                                SymbolType.SERVICE,
                                SymbolType.REPOSITORY,
                                SymbolType.ENTITY,
                            }:
                                symbol_id_by_short_name.setdefault(sym.name, []).append(
                                    (fid, sym_row.id)
                                )
                        else:
                            pending_children.append((fid, sym))

                for fid, sym in pending_children:
                    parent_entry = symbol_id_by_qname.get(sym.parent_qualified_name or "")
                    parent_id = parent_entry[1] if parent_entry else None
                    sym_row = Symbol(
                        version_id=version.id,
                        file_id=fid,
                        name=sym.name,
                        qualified_name=sym.qualified_name,
                        symbol_type=sym.symbol_type,
                        annotations=sym.annotations,
                        signature=sym.signature,
                        start_line=sym.start_line,
                        end_line=sym.end_line,
                        parent_symbol_id=parent_id,
                    )
                    db.add(sym_row)
                    await db.flush()
                    symbol_id_by_qname[sym.qualified_name] = (fid, sym_row.id)
                    if sym.symbol_type in {
                        SymbolType.CLASS,
                        SymbolType.INTERFACE,
                        SymbolType.CONTROLLER,
                        SymbolType.SERVICE,
                        SymbolType.REPOSITORY,
                        SymbolType.ENTITY,
                    }:
                        symbol_id_by_short_name.setdefault(sym.name, []).append((fid, sym_row.id))

                # Insert dependencies with resolved internal targets
                dep_count = 0
                for parsed in parse_results:
                    src_fid = file_id_by_path[parsed.file_path]
                    for dep in parsed.dependencies:
                        src_sym_entry = (
                            symbol_id_by_qname.get(dep.source_symbol_qualified_name)
                            if dep.source_symbol_qualified_name
                            else None
                        )
                        target_fid, target_sid = resolve_dependency_target(
                            source_file_path=parsed.file_path,
                            dep=dep,
                            file_id_by_path=file_id_by_path,
                            symbol_id_by_qname=symbol_id_by_qname,
                            symbol_id_by_short_name=symbol_id_by_short_name,
                            source_package=parsed.package_name,
                            source_imports=parsed.imports,
                        )
                        if target_fid == src_fid:
                            continue
                        db.add(
                            Dependency(
                                version_id=version.id,
                                source_file_id=src_fid,
                                source_symbol_id=src_sym_entry[1] if src_sym_entry else None,
                                target_file_id=target_fid,
                                target_symbol_id=target_sid,
                                target_name=dep.target_name,
                                dependency_type=dep.dependency_type,
                                confidence=dep.confidence,
                                evidence_line=dep.evidence_line,
                            )
                        )
                        dep_count += 1

                # Build and insert AST-aware code chunks
                chunk_count = 0
                for disc_file, parsed in zip(discovery.files, parse_results):
                    fid = file_id_by_path[disc_file.relative_path]
                    candidates = build_ast_chunks(disc_file, parsed)
                    for ch in candidates:
                        sym_entry = (
                            symbol_id_by_qname.get(ch.symbol_qualified_name)
                            if ch.symbol_qualified_name
                            else None
                        )
                        db.add(
                            CodeChunk(
                                version_id=version.id,
                                file_id=fid,
                                symbol_id=sym_entry[1] if sym_entry else None,
                                chunk_index=ch.chunk_index,
                                language=ch.language,
                                file_path=ch.file_path,
                                symbol_name=ch.symbol_name,
                                chunk_type=ch.chunk_type,
                                start_line=ch.start_line,
                                end_line=ch.end_line,
                                content=ch.content,
                                content_hash=compute_chunk_content_hash(
                                    ch.file_path, ch.symbol_name, ch.content
                                ),
                                token_count=ch.token_count,
                                metadata_json=ch.metadata_json,
                            )
                        )
                        chunk_count += 1

                await db.commit()
                invalidate_bm25_cache(version.id)

                # Optional Stage 5: Vector embeddings when OpenAI API key is configured
                embeddings_status = "skipped_missing_api_key"
                chunks_embedded = 0
                embeddings_reused = 0
                if cfg.openai_configured and chunk_count > 0:
                    version.status = VersionStatus.EMBEDDING
                    version.progress_pct = 90
                    await db.commit()
                    try:
                        emb_summary = await generate_embeddings_for_version(
                            version_id=version.id,
                            db=db,
                            settings=cfg,
                        )
                        embeddings_status = "completed"
                        chunks_embedded = emb_summary.newly_embedded
                        embeddings_reused = emb_summary.reused_from_cache
                    except (EmbeddingConfigError, EmbeddingGenerationError) as emb_exc:
                        await db.rollback()
                        repo = await db.scalar(
                            select(Repository).where(Repository.id == repository_id)
                        )
                        version = await db.scalar(
                            select(RepositoryVersion).where(RepositoryVersion.id == version_id)
                        )
                        assert repo is not None and version is not None
                        embeddings_status = f"failed: {_sanitize_error(str(emb_exc))}"
                        logger.warning(
                            "Embedding stage failed for %s/%s; keeping AST index: %s",
                            repo.owner,
                            repo.name,
                            embeddings_status,
                        )

                warnings = [w for pr in parse_results for w in pr.warnings]
                version.status = VersionStatus.COMPLETED
                version.progress_pct = 100
                version.indexed_at = datetime.now(timezone.utc)
                version.stats_json = {
                    "files_indexed": len(discovery.files),
                    "symbols_extracted": len(symbol_id_by_qname),
                    "dependencies_extracted": dep_count,
                    "chunks_created": chunk_count,
                    "embeddings_status": embeddings_status,
                    "chunks_embedded": chunks_embedded,
                    "embeddings_reused": embeddings_reused,
                    "excluded_ignored": discovery.excluded_ignored,
                    "excluded_binary_or_large": discovery.excluded_binary_or_large,
                    "excluded_secrets": discovery.excluded_secrets,
                    "repo_size_bytes": cloned.size_bytes,
                    "parse_warnings_count": len(warnings),
                    "parse_warnings": warnings[:25],
                }
                repo.active_version_id = version.id
                await db.commit()
                logger.info(
                    "Completed ingestion for %s/%s (%s): %d files, %d symbols, %d chunks.",
                    repo.owner,
                    repo.name,
                    cloned.commit_sha[:8],
                    len(discovery.files),
                    len(symbol_id_by_qname),
                    chunk_count,
                )

        except (GitHubMetadataError, GitCloneError, ValueError) as exc:
            await db.rollback()
            v = await db.scalar(select(RepositoryVersion).where(RepositoryVersion.id == version_id))
            if v is not None:
                v.status = VersionStatus.FAILED
                v.error_message = _sanitize_error(str(exc))
                await db.commit()
            logger.warning("Ingestion failed for repo %s: %s", repository_id, _sanitize_error(str(exc)))
        except Exception as exc:  # noqa: BLE001
            await db.rollback()
            v = await db.scalar(select(RepositoryVersion).where(RepositoryVersion.id == version_id))
            if v is not None:
                v.status = VersionStatus.FAILED
                v.error_message = _sanitize_error(f"Unexpected ingestion error ({type(exc).__name__}): {exc}")
                await db.commit()
            logger.exception("Unexpected error during ingestion of repo %s", repository_id)
