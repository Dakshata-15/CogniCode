"""Shared database persistence helpers for AST symbols, resolved dependencies, and code chunks."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.chunking.ast_chunker import build_ast_chunks
from app.embeddings.openai_embedder import compute_chunk_content_hash
from app.ingestion.file_discovery import DiscoveredFile
from app.models.enums import SymbolType
from app.models.repository import CodeChunk, Dependency, Symbol
from app.parsing.base import FileParseResult
from app.parsing.registry import resolve_dependency_target

STRUCTURAL_SYMBOL_TYPES = {
    SymbolType.CLASS,
    SymbolType.INTERFACE,
    SymbolType.CONTROLLER,
    SymbolType.SERVICE,
    SymbolType.REPOSITORY,
    SymbolType.ENTITY,
}


async def persist_parsed_symbols(
    db: AsyncSession,
    version_id: uuid.UUID,
    parse_results: list[FileParseResult],
    file_id_by_path: dict[str, uuid.UUID],
    symbol_id_by_qname: dict[str, tuple[uuid.UUID, uuid.UUID]],
    symbol_id_by_short_name: dict[str, list[tuple[uuid.UUID, uuid.UUID]]],
) -> int:
    """Insert top-level and child symbols for parsed files and populate lookup maps."""
    pending_children = []
    inserted = 0

    for parsed in parse_results:
        fid = file_id_by_path[parsed.file_path]
        for sym in parsed.symbols:
            if sym.parent_qualified_name is None:
                sym_row = Symbol(
                    version_id=version_id,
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
                if sym.symbol_type in STRUCTURAL_SYMBOL_TYPES:
                    symbol_id_by_short_name.setdefault(sym.name, []).append((fid, sym_row.id))
                inserted += 1
            else:
                pending_children.append((fid, sym))

    for fid, sym in pending_children:
        parent_entry = symbol_id_by_qname.get(sym.parent_qualified_name or "")
        parent_id = parent_entry[1] if parent_entry else None
        sym_row = Symbol(
            version_id=version_id,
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
        if sym.symbol_type in STRUCTURAL_SYMBOL_TYPES:
            symbol_id_by_short_name.setdefault(sym.name, []).append((fid, sym_row.id))
        inserted += 1

    return inserted


def persist_parsed_dependencies(
    db: AsyncSession,
    version_id: uuid.UUID,
    parse_results: list[FileParseResult],
    file_id_by_path: dict[str, uuid.UUID],
    symbol_id_by_qname: dict[str, tuple[uuid.UUID, uuid.UUID]],
    symbol_id_by_short_name: dict[str, list[tuple[uuid.UUID, uuid.UUID]]],
) -> int:
    """Resolve and stage Dependency rows for parsed files using complete version symbol maps."""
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
                    version_id=version_id,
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
    return dep_count


def persist_chunks_for_files(
    db: AsyncSession,
    version_id: uuid.UUID,
    files_and_parsed: list[tuple[DiscoveredFile, FileParseResult]],
    file_id_by_path: dict[str, uuid.UUID],
    symbol_id_by_qname: dict[str, tuple[uuid.UUID, uuid.UUID]],
) -> list[CodeChunk]:
    """Build AST-aware CodeChunk rows with deterministic content_hash and stage them."""
    created: list[CodeChunk] = []
    for disc_file, parsed in files_and_parsed:
        fid = file_id_by_path[disc_file.relative_path]
        candidates = build_ast_chunks(disc_file, parsed)
        for ch in candidates:
            sym_entry = (
                symbol_id_by_qname.get(ch.symbol_qualified_name)
                if ch.symbol_qualified_name
                else None
            )
            row = CodeChunk(
                version_id=version_id,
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
            db.add(row)
            created.append(row)
    return created
