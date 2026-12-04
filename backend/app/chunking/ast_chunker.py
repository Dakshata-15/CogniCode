"""AST-aware code chunker preserving symbol boundaries and exact line ranges."""

from dataclasses import dataclass, field
from typing import Any

from app.ingestion.file_discovery import DiscoveredFile
from app.parsing.base import FileParseResult, ParsedSymbol


@dataclass(slots=True)
class ChunkCandidate:
    """Chunk ready for database persistence and retrieval indexing."""

    chunk_index: int
    file_path: str
    language: str
    symbol_qualified_name: str | None
    symbol_name: str | None
    chunk_type: str
    start_line: int
    end_line: int
    content: str
    token_count: int
    metadata_json: dict[str, Any] = field(default_factory=dict)


def _approx_tokens(text: str) -> int:
    return max(1, len(text.split()))


def _split_line_window(
    lines: list[str],
    start_line: int,
    end_line: int,
    max_lines: int = 120,
    max_chars: int = 3200,
    overlap_lines: int = 10,
) -> list[tuple[int, int, str]]:
    """Slice 1-based [start_line, end_line] into bounded windows without breaking line numbers."""
    windows: list[tuple[int, int, str]] = []
    cursor = start_line
    while cursor <= end_line:
        win_end = min(end_line, cursor + max_lines - 1)
        # Shrink window if character budget exceeded
        while win_end > cursor:
            snippet = "\n".join(lines[cursor - 1 : win_end])
            if len(snippet) <= max_chars:
                break
            win_end = max(cursor, win_end - max(1, (win_end - cursor) // 4))

        snippet = "\n".join(lines[cursor - 1 : win_end])
        windows.append((cursor, win_end, snippet))
        if win_end >= end_line:
            break
        cursor = max(cursor + 1, win_end - overlap_lines + 1)
    return windows


def build_ast_chunks(
    file: DiscoveredFile,
    parse_result: FileParseResult,
    max_chunk_lines: int = 120,
    max_chunk_chars: int = 3200,
) -> list[ChunkCandidate]:
    """Create AST-boundary chunks for parsed files, falling back to line windows otherwise."""
    lines = file.content.splitlines()
    if not lines:
        return []

    total_lines = len(lines)
    chunks: list[ChunkCandidate] = []
    idx = 0

    def add_chunk(
        s_line: int,
        e_line: int,
        symbol_qname: str | None,
        symbol_name: str | None,
        chunk_type: str,
        annotations: list[str] | None = None,
    ) -> None:
        nonlocal idx
        s_clamped = max(1, min(s_line, total_lines))
        e_clamped = max(s_clamped, min(e_line, total_lines))
        for w_start, w_end, snippet in _split_line_window(
            lines,
            s_clamped,
            e_clamped,
            max_lines=max_chunk_lines,
            max_chars=max_chunk_chars,
        ):
            if not snippet.strip():
                continue
            chunks.append(
                ChunkCandidate(
                    chunk_index=idx,
                    file_path=file.relative_path,
                    language=file.language,
                    symbol_qualified_name=symbol_qname,
                    symbol_name=symbol_name,
                    chunk_type=chunk_type,
                    start_line=w_start,
                    end_line=w_end,
                    content=snippet,
                    token_count=_approx_tokens(snippet),
                    metadata_json={
                        "annotations": annotations or [],
                        "is_important": file.is_important,
                    },
                )
            )
            idx += 1

    symbols = sorted(parse_result.symbols, key=lambda s: (s.start_line, s.end_line))
    if not symbols:
        add_chunk(1, total_lines, None, None, "file_window")
        return chunks

    children_by_parent: dict[str, list[ParsedSymbol]] = {}
    for sym in symbols:
        if sym.parent_qualified_name:
            children_by_parent.setdefault(sym.parent_qualified_name, []).append(sym)

    first_sym_start = symbols[0].start_line
    if first_sym_start > 1:
        header_lines = lines[: first_sym_start - 1]
        if sum(1 for ln in header_lines if ln.strip()) >= 2:
            add_chunk(1, first_sym_start - 1, None, None, "module_header")

    for sym in symbols:
        children = children_by_parent.get(sym.qualified_name, [])
        if children:
            # Emit class/controller/service header (fields & annotations) up to first child method
            first_child_start = min(c.start_line for c in children)
            if first_child_start > sym.start_line:
                add_chunk(
                    sym.start_line,
                    first_child_start - 1,
                    sym.qualified_name,
                    sym.name,
                    f"{sym.symbol_type.value.lower()}_header",
                    sym.annotations,
                )
        else:
            add_chunk(
                sym.start_line,
                sym.end_line,
                sym.qualified_name,
                sym.name,
                sym.symbol_type.value.lower(),
                sym.annotations,
            )

    if not chunks:
        add_chunk(1, total_lines, None, None, "file_window")

    return chunks
