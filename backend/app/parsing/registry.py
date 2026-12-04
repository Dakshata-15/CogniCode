"""Fault-tolerant AST parser registry and intra-repository dependency linker."""

from pathlib import Path, PurePosixPath
import uuid

from app.parsing.base import FileParseResult, ParsedDependency
from app.parsing.java_spring_parser import parse_java_file
from app.parsing.js_ts_parser import parse_js_ts_file
from app.parsing.python_parser import parse_python_file


def parse_source_file(file_path: str, language: str, content: str) -> FileParseResult:
    """Dispatch AST parsing by language and isolate parser errors per file."""
    try:
        if language == "python":
            return parse_python_file(file_path, content)
        if language == "java":
            return parse_java_file(file_path, content)
        if language in {"javascript", "typescript"}:
            return parse_js_ts_file(file_path, content, language)
    except Exception as exc:  # noqa: BLE001
        return FileParseResult(
            file_path=file_path,
            language=language,
            has_syntax_errors=True,
            warnings=[f"Parser error in {file_path}: {type(exc).__name__}"],
        )

    return FileParseResult(file_path=file_path, language=language)


def resolve_dependency_target(
    source_file_path: str,
    dep: ParsedDependency,
    file_id_by_path: dict[str, uuid.UUID],
    symbol_id_by_qname: dict[str, tuple[uuid.UUID, uuid.UUID]],
    symbol_id_by_short_name: dict[str, list[tuple[uuid.UUID, uuid.UUID]]],
) -> tuple[uuid.UUID | None, uuid.UUID | None]:
    """Resolve an import, inheritance, or injection target to an internal file/symbol if present."""
    target = dep.target_name.strip()

    # 1. Exact qualified symbol match (e.g. com.acme.service.OrderService)
    if target in symbol_id_by_qname:
        return symbol_id_by_qname[target]

    # 2. Short class/type name match (e.g. OrderService in @Autowired or extends)
    short = target.split(".")[-1]
    candidates = symbol_id_by_short_name.get(short, [])
    if len(candidates) == 1:
        return candidates[0]

    # 3. Relative JS/TS import resolution (e.g. ./services/api or ../types/order)
    if target.startswith("."):
        base_dir = PurePosixPath(source_file_path).parent
        # Normalize .. segments safely using PurePosixPath logic
        parts: list[str] = []
        for part in (base_dir / target).parts:
            if part in {".", ""}:
                continue
            if part == "..":
                if parts:
                    parts.pop()
            else:
                parts.append(part)
        norm = "/".join(parts)
        for suffix in ("", ".ts", ".tsx", ".js", ".jsx", "/index.ts", "/index.tsx", "/index.js"):
            candidate_path = f"{norm}{suffix}"
            if candidate_path in file_id_by_path:
                return file_id_by_path[candidate_path], None

    # 4. Python dotted import resolution (e.g. app.services.order_service -> backend/app/services/order_service.py)
    dotted_as_path = target.replace(".", "/")
    for indexed_path, fid in file_id_by_path.items():
        no_ext = indexed_path.rsplit(".", 1)[0]
        if no_ext == dotted_as_path or no_ext.endswith(f"/{dotted_as_path}") or no_ext.endswith(
            f"/{dotted_as_path}/__init__"
        ):
            return fid, None

    return None, None
