"""Unit tests for AST-aware code chunking."""

import hashlib

from app.chunking.ast_chunker import build_ast_chunks
from app.ingestion.file_discovery import DiscoveredFile
from app.parsing.registry import parse_source_file


def _make_file(path: str, lang: str, content: str) -> DiscoveredFile:
    return DiscoveredFile(
        relative_path=path,
        language=lang,
        sha256=hashlib.sha256(content.encode("utf-8")).hexdigest(),
        size_bytes=len(content.encode("utf-8")),
        line_count=len(content.splitlines()),
        content=content,
        is_important=True,
    )


def test_ast_chunker_preserves_symbol_boundaries_and_lines() -> None:
    code = """import os
from typing import Any

class PaymentService:
    currency = "USD"

    def charge(self, amount: float) -> bool:
        return amount > 0

    def refund(self, tx_id: str) -> bool:
        return bool(tx_id)
"""
    disc = _make_file("app/services/payment.py", "python", code)
    parsed = parse_source_file(disc.relative_path, disc.language, code)
    chunks = build_ast_chunks(disc, parsed)

    types = [c.chunk_type for c in chunks]
    assert "module_header" in types
    assert "class_header" in types
    assert "method" in types

    charge_chunk = next(c for c in chunks if c.symbol_name == "charge")
    assert "def charge" in charge_chunk.content
    assert charge_chunk.start_line == 7
    assert charge_chunk.end_line == 8


def test_ast_chunker_falls_back_for_non_ast_files() -> None:
    md = "\n".join(f"Line {i}" for i in range(1, 200))
    disc = _make_file("README.md", "markdown", md)
    parsed = parse_source_file(disc.relative_path, disc.language, md)
    chunks = build_ast_chunks(disc, parsed, max_chunk_lines=80)

    assert len(chunks) >= 3
    assert all(c.chunk_type == "file_window" for c in chunks)
    assert chunks[0].start_line == 1
    assert chunks[0].end_line == 80
