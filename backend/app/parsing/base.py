"""Shared AST extraction types and helpers."""

from dataclasses import dataclass, field

from app.models.enums import DependencyConfidence, DependencyType, SymbolType


@dataclass(slots=True)
class ParsedSymbol:
    """Extracted symbol from a single source file."""

    name: str
    qualified_name: str
    symbol_type: SymbolType
    start_line: int
    end_line: int
    annotations: list[str] = field(default_factory=list)
    signature: str | None = None
    parent_qualified_name: str | None = None


@dataclass(slots=True)
class ParsedDependency:
    """Extracted import, inheritance, injection, or call reference."""

    target_name: str
    dependency_type: DependencyType
    evidence_line: int
    source_symbol_qualified_name: str | None = None
    confidence: DependencyConfidence = DependencyConfidence.VERIFIED_STATIC


@dataclass(slots=True)
class FileParseResult:
    """Structured parse output for one source file."""

    file_path: str
    language: str
    package_name: str | None = None
    imports: list[str] = field(default_factory=list)
    symbols: list[ParsedSymbol] = field(default_factory=list)
    dependencies: list[ParsedDependency] = field(default_factory=list)
    has_syntax_errors: bool = False
    warnings: list[str] = field(default_factory=list)


def decode_node(source_bytes: bytes, node) -> str:
    """Decode UTF-8 text slice for a Tree-sitter node."""
    return source_bytes[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def first_line_signature(source_bytes: bytes, node, max_len: int = 240) -> str:
    """Extract the declaration header line for a symbol node."""
    text = decode_node(source_bytes, node)
    first_line = text.splitlines()[0].strip() if text else ""
    if len(first_line) > max_len:
        return first_line[: max_len - 3] + "..."
    return first_line
