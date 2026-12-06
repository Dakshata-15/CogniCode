"""Repository Explorer endpoints: file tree, source code viewer, symbol & search APIs."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.enums import VersionStatus
from app.models.repository import (
    Dependency,
    IndexedFile,
    Repository,
    RepositoryVersion,
    Symbol,
)
from app.schemas.explorer import (
    ExplorerSearchHit,
    ExplorerSearchResponse,
    FileContentResponse,
    FileDependencySummary,
    RepositoryTreeResponse,
    SymbolSummary,
    TreeNode,
)

router = APIRouter(prefix="/repositories", tags=["explorer"])


async def _get_active_version(repo_id: uuid.UUID, db: AsyncSession) -> RepositoryVersion:
    repo = await db.scalar(select(Repository).where(Repository.id == repo_id))
    if repo is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Repository not found.")

    version: RepositoryVersion | None = None
    if repo.active_version_id is not None:
        version = await db.scalar(
            select(RepositoryVersion).where(RepositoryVersion.id == repo.active_version_id)
        )
    if version is None:
        version = await db.scalar(
            select(RepositoryVersion)
            .where(
                RepositoryVersion.repository_id == repo.id,
                RepositoryVersion.status.in_([VersionStatus.COMPLETED, VersionStatus.READY]),
            )
            .order_by(RepositoryVersion.created_at.desc())
        )
    if version is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Repository has no completed snapshot yet. Wait for ingestion to finish or re-ingest.",
        )
    return version


def _build_nested_tree(
    files: list[IndexedFile],
    symbol_counts: dict[uuid.UUID, int],
) -> list[TreeNode]:
    root_children: dict[str, dict] = {}

    for f in files:
        parts = [p for p in f.file_path.split("/") if p]
        cursor = root_children
        accumulated: list[str] = []
        for idx, part in enumerate(parts):
            accumulated.append(part)
            cur_path = "/".join(accumulated)
            is_last = idx == len(parts) - 1
            if is_last:
                cursor[part] = {
                    "node": TreeNode(
                        name=part,
                        path=cur_path,
                        node_type="file",
                        language=f.language,
                        line_count=f.line_count,
                        is_important=f.is_important,
                        symbol_count=symbol_counts.get(f.id, 0),
                    ),
                    "children": {},
                }
            else:
                if part not in cursor:
                    cursor[part] = {
                        "node": TreeNode(name=part, path=cur_path, node_type="dir"),
                        "children": {},
                    }
                cursor = cursor[part]["children"]

    def materialize(bucket: dict[str, dict]) -> list[TreeNode]:
        dirs: list[TreeNode] = []
        leaf_files: list[TreeNode] = []
        for entry in bucket.values():
            node: TreeNode = entry["node"]
            if node.node_type == "dir":
                node.children = materialize(entry["children"])
                dirs.append(node)
            else:
                leaf_files.append(node)
        dirs.sort(key=lambda n: n.name.lower())
        leaf_files.sort(key=lambda n: n.name.lower())
        return dirs + leaf_files

    return materialize(root_children)


@router.get("/{repo_id}/tree", response_model=RepositoryTreeResponse)
async def get_repository_tree(
    repo_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> RepositoryTreeResponse:
    """Return the indexed directory/file tree for the repository's active snapshot."""
    version = await _get_active_version(repo_id, db)

    files = list(
        (
            await db.scalars(
                select(IndexedFile)
                .where(IndexedFile.version_id == version.id)
                .order_by(IndexedFile.file_path.asc())
            )
        ).all()
    )

    counts_rows = (
        await db.execute(
            select(Symbol.file_id, func.count(Symbol.id))
            .where(Symbol.version_id == version.id)
            .group_by(Symbol.file_id)
        )
    ).all()
    symbol_counts = {row[0]: int(row[1]) for row in counts_rows}

    return RepositoryTreeResponse(
        repository_id=repo_id,
        version_id=version.id,
        commit_sha=version.commit_sha,
        total_files=len(files),
        languages=version.languages_json,
        tree=_build_nested_tree(files, symbol_counts),
    )


@router.get("/{repo_id}/files", response_model=FileContentResponse)
async def get_repository_file(
    repo_id: uuid.UUID,
    path: str = Query(..., min_length=1, max_length=1000),
    db: AsyncSession = Depends(get_db),
) -> FileContentResponse:
    """Return indexed source content, extracted AST symbols, and file dependencies."""
    if "\x00" in path or "\\" in path or path.startswith("/"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid file path.")
    clean_path = path.strip()
    if (
        not clean_path
        or ".." in clean_path.split("/")
        or (len(clean_path) >= 2 and clean_path[0].isalpha() and clean_path[1] == ":")
    ):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid file path.")

    version = await _get_active_version(repo_id, db)
    file_row = await db.scalar(
        select(IndexedFile).where(
            IndexedFile.version_id == version.id,
            IndexedFile.file_path == clean_path,
        )
    )
    if file_row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found in active snapshot.")

    symbols = list(
        (
            await db.scalars(
                select(Symbol)
                .where(Symbol.file_id == file_row.id)
                .order_by(Symbol.start_line.asc())
            )
        ).all()
    )

    dep_rows = (
        await db.execute(
            select(Dependency, IndexedFile.file_path)
            .outerjoin(IndexedFile, Dependency.target_file_id == IndexedFile.id)
            .where(Dependency.source_file_id == file_row.id)
            .order_by(Dependency.evidence_line.asc())
        )
    ).all()

    dependencies = [
        FileDependencySummary(
            target_name=dep.target_name,
            target_file_path=target_path,
            dependency_type=dep.dependency_type,
            confidence=dep.confidence,
            evidence_line=dep.evidence_line,
        )
        for dep, target_path in dep_rows
    ]

    return FileContentResponse(
        repository_id=repo_id,
        version_id=version.id,
        file_path=file_row.file_path,
        language=file_row.language,
        sha256=file_row.sha256,
        size_bytes=file_row.size_bytes,
        line_count=file_row.line_count,
        is_important=file_row.is_important,
        content=file_row.content,
        symbols=[SymbolSummary.model_validate(s) for s in symbols],
        dependencies=dependencies,
    )


@router.get("/{repo_id}/search", response_model=ExplorerSearchResponse)
async def search_explorer(
    repo_id: uuid.UUID,
    q: str = Query(..., min_length=1, max_length=200),
    db: AsyncSession = Depends(get_db),
) -> ExplorerSearchResponse:
    """Search indexed file paths and extracted AST symbols."""
    version = await _get_active_version(repo_id, db)
    escaped_query = (
        q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    )
    pattern = f"%{escaped_query}%"

    file_rows = list(
        (
            await db.scalars(
                select(IndexedFile)
                .where(
                    IndexedFile.version_id == version.id,
                    IndexedFile.file_path.ilike(pattern, escape="\\"),
                )
                .order_by(IndexedFile.file_path.asc())
                .limit(25)
            )
        ).all()
    )

    sym_rows = (
        await db.execute(
            select(Symbol, IndexedFile.file_path, IndexedFile.language)
            .join(IndexedFile, Symbol.file_id == IndexedFile.id)
            .where(
                Symbol.version_id == version.id,
                (
                    Symbol.name.ilike(pattern, escape="\\")
                    | Symbol.qualified_name.ilike(pattern, escape="\\")
                ),
            )
            .order_by(Symbol.name.asc())
            .limit(40)
        )
    ).all()

    hits: list[ExplorerSearchHit] = [
        ExplorerSearchHit(
            hit_type="file",
            file_path=f.file_path,
            language=f.language,
        )
        for f in file_rows
    ]
    hits.extend(
        ExplorerSearchHit(
            hit_type="symbol",
            file_path=fpath,
            language=lang,
            symbol_name=sym.name,
            symbol_type=sym.symbol_type,
            start_line=sym.start_line,
            end_line=sym.end_line,
        )
        for sym, fpath, lang in sym_rows
    )

    return ExplorerSearchResponse(query=q.strip(), hits=hits[:50])
