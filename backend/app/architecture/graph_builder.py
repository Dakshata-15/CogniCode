"""Service-layer builder for directed, cycle-safe, deduplicated repository architecture graphs."""

from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import PurePosixPath
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import DependencyConfidence, DependencyType, SymbolType
from app.models.repository import Dependency, IndexedFile, Symbol

# Priority order when determining the primary architectural role of a file from its AST symbols
_ROLE_PRIORITY: dict[SymbolType, int] = {
    SymbolType.CONTROLLER: 1,
    SymbolType.SERVICE: 2,
    SymbolType.REPOSITORY: 3,
    SymbolType.ENTITY: 4,
    SymbolType.INTERFACE: 5,
    SymbolType.CLASS: 6,
    SymbolType.ENDPOINT: 7,
    SymbolType.FUNCTION: 8,
    SymbolType.METHOD: 9,
}

_NON_GRAPH_LANGUAGES = {"markdown", "text", "properties", "xml", "json", "yaml", "toml", "css", "html", "sql"}


def _is_test_path(file_path: str) -> bool:
    lower = file_path.lower()
    name = PurePosixPath(lower).name
    return (
        lower.startswith("src/test/")
        or "/test/" in lower
        or "/tests/" in lower
        or "__tests__" in lower
        or name.startswith("test_")
        or name.endswith("test.java")
        or name.endswith("tests.java")
        or ".test." in name
        or ".spec." in name
    )


def _derive_module(file_path: str) -> str:
    parent = PurePosixPath(file_path).parent.as_posix()
    return "." if parent == "" else parent


def _derive_node_type(file_row: IndexedFile, symbols: list[Symbol]) -> str:
    if _is_test_path(file_row.file_path):
        return "TEST"
    if not symbols:
        return "MODULE"
    best = min(symbols, key=lambda s: _ROLE_PRIORITY.get(s.symbol_type, 99))
    return best.symbol_type.value


def _derive_label(file_row: IndexedFile, symbols: list[Symbol]) -> str:
    top_level = [s for s in symbols if s.parent_symbol_id is None]
    if len(top_level) == 1:
        return top_level[0].name
    if top_level:
        best = min(top_level, key=lambda s: _ROLE_PRIORITY.get(s.symbol_type, 99))
        return best.name
    return PurePosixPath(file_row.file_path).name


@dataclass(slots=True)
class GraphNodeData:
    id: str
    file_id: uuid.UUID
    label: str
    file_path: str
    module: str
    node_type: str
    language: str
    line_count: int
    start_line: int
    end_line: int
    is_important: bool
    is_test: bool
    annotations: list[str] = field(default_factory=list)
    symbol_count: int = 0
    in_degree: int = 0
    out_degree: int = 0


@dataclass(slots=True)
class GraphEdgeData:
    id: str
    source: str
    target: str
    dependency_type: DependencyType
    confidence: DependencyConfidence
    target_name: str
    evidence_lines: list[int] = field(default_factory=list)
    label: str = ""


@dataclass(slots=True)
class ArchitectureGraphResult:
    repository_id: uuid.UUID
    version_id: uuid.UUID
    commit_sha: str
    nodes: list[GraphNodeData]
    edges: list[GraphEdgeData]
    modules: list[str]
    node_type_counts: dict[str, int]
    total_nodes_available: int
    truncated: bool


@dataclass(slots=True)
class NodeDetailResult:
    node: GraphNodeData
    symbols: list[Symbol]
    incoming_edges: list[tuple[GraphEdgeData, GraphNodeData]]
    outgoing_edges: list[tuple[GraphEdgeData, GraphNodeData]]


async def _load_snapshot_graph_inputs(
    version_id: uuid.UUID,
    db: AsyncSession,
) -> tuple[list[IndexedFile], dict[uuid.UUID, list[Symbol]], list[Dependency]]:
    files = list(
        (
            await db.scalars(
                select(IndexedFile)
                .where(IndexedFile.version_id == version_id)
                .order_by(IndexedFile.file_path.asc())
            )
        ).all()
    )
    symbols = list(
        (
            await db.scalars(
                select(Symbol)
                .where(Symbol.version_id == version_id)
                .order_by(Symbol.start_line.asc())
            )
        ).all()
    )
    deps = list(
        (
            await db.scalars(
                select(Dependency)
                .where(Dependency.version_id == version_id)
                .order_by(Dependency.evidence_line.asc())
            )
        ).all()
    )
    symbols_by_file: dict[uuid.UUID, list[Symbol]] = defaultdict(list)
    for sym in symbols:
        symbols_by_file[sym.file_id].append(sym)
    return files, symbols_by_file, deps


def _build_node_map(
    files: list[IndexedFile],
    symbols_by_file: dict[uuid.UUID, list[Symbol]],
) -> dict[uuid.UUID, GraphNodeData]:
    nodes: dict[uuid.UUID, GraphNodeData] = {}
    for f in files:
        file_syms = symbols_by_file.get(f.id, [])
        top_syms = [s for s in file_syms if s.parent_symbol_id is None]
        annotations: list[str] = []
        seen_ann: set[str] = set()
        for sym in top_syms:
            for ann in sym.annotations:
                if ann not in seen_ann:
                    seen_ann.add(ann)
                    annotations.append(ann)

        start_line = min((s.start_line for s in top_syms), default=1)
        end_line = max((s.end_line for s in top_syms), default=f.line_count)
        nodes[f.id] = GraphNodeData(
            id=str(f.id),
            file_id=f.id,
            label=_derive_label(f, file_syms),
            file_path=f.file_path,
            module=_derive_module(f.file_path),
            node_type=_derive_node_type(f, file_syms),
            language=f.language,
            line_count=f.line_count,
            start_line=start_line,
            end_line=end_line,
            is_important=f.is_important,
            is_test=_is_test_path(f.file_path),
            annotations=annotations,
            symbol_count=len(file_syms),
        )
    return nodes


def deduplicate_edges(
    deps: list[Dependency],
    allowed_file_ids: set[uuid.UUID],
) -> list[GraphEdgeData]:
    """Build directed deduplicated edges over allowed_file_ids, preserving all evidence lines."""
    grouped: dict[tuple[uuid.UUID, uuid.UUID, DependencyType], GraphEdgeData] = {}
    for dep in deps:
        if dep.target_file_id is None:
            continue
        if dep.source_file_id == dep.target_file_id:
            continue
        if dep.source_file_id not in allowed_file_ids or dep.target_file_id not in allowed_file_ids:
            continue

        key = (dep.source_file_id, dep.target_file_id, dep.dependency_type)
        if key not in grouped:
            grouped[key] = GraphEdgeData(
                id=f"{dep.source_file_id}->{dep.target_file_id}:{dep.dependency_type.value}",
                source=str(dep.source_file_id),
                target=str(dep.target_file_id),
                dependency_type=dep.dependency_type,
                confidence=dep.confidence,
                target_name=dep.target_name,
                evidence_lines=[dep.evidence_line],
                label=dep.dependency_type.value,
            )
        else:
            existing = grouped[key]
            if dep.evidence_line not in existing.evidence_lines:
                existing.evidence_lines.append(dep.evidence_line)
            if dep.confidence == DependencyConfidence.VERIFIED_STATIC:
                existing.confidence = DependencyConfidence.VERIFIED_STATIC

    for edge in grouped.values():
        edge.evidence_lines.sort()
    return list(grouped.values())


async def build_architecture_graph(
    repository_id: uuid.UUID,
    version_id: uuid.UUID,
    commit_sha: str,
    db: AsyncSession,
    module_filter: str | None = None,
    node_type_filter: str | None = None,
    search: str | None = None,
    include_tests: bool = False,
    include_isolated: bool = False,
    limit: int = 150,
) -> ArchitectureGraphResult:
    """Construct a bounded, filtered architecture graph from indexed files, symbols, and dependencies."""
    files, symbols_by_file, deps = await _load_snapshot_graph_inputs(version_id, db)

    # Focus graph on source/code files unless a non-code file has symbols or explicit dependencies
    dep_file_ids = {
        d.source_file_id for d in deps if d.target_file_id is not None
    } | {
        d.target_file_id for d in deps if d.target_file_id is not None
    }
    relevant_files = [
        f
        for f in files
        if (f.language not in _NON_GRAPH_LANGUAGES or f.id in dep_file_ids or bool(symbols_by_file.get(f.id)))
    ]

    all_nodes = _build_node_map(relevant_files, symbols_by_file)
    all_edges = deduplicate_edges(deps, set(all_nodes.keys()))

    # Compute degrees on full graph first
    for edge in all_edges:
        src_node = all_nodes.get(uuid.UUID(edge.source))
        tgt_node = all_nodes.get(uuid.UUID(edge.target))
        if src_node:
            src_node.out_degree += 1
        if tgt_node:
            tgt_node.in_degree += 1

    all_modules = sorted({n.module for n in all_nodes.values()})

    q_lower = search.strip().lower() if search else None
    type_upper = node_type_filter.strip().upper() if node_type_filter else None
    mod_clean = module_filter.strip() if module_filter else None

    filtered_nodes: list[GraphNodeData] = []
    for node in all_nodes.values():
        if not include_tests and node.is_test:
            continue
        if not include_isolated and node.in_degree == 0 and node.out_degree == 0 and node.symbol_count == 0:
            continue
        if mod_clean and mod_clean not in node.module:
            continue
        if type_upper and node.node_type != type_upper:
            continue
        if q_lower and q_lower not in node.label.lower() and q_lower not in node.file_path.lower():
            continue
        filtered_nodes.append(node)

    # Prioritize connected & architectural components if graph exceeds limit
    filtered_nodes.sort(
        key=lambda n: (
            -(n.in_degree + n.out_degree),
            0 if n.node_type in {"CONTROLLER", "SERVICE", "REPOSITORY", "ENTITY"} else 1,
            n.file_path,
        )
    )

    total_available = len(filtered_nodes)
    truncated = total_available > limit
    kept_nodes = filtered_nodes[:limit]
    kept_ids = {n.file_id for n in kept_nodes}

    kept_edges = [
        e for e in all_edges if uuid.UUID(e.source) in kept_ids and uuid.UUID(e.target) in kept_ids
    ]

    type_counts: dict[str, int] = defaultdict(int)
    for n in kept_nodes:
        type_counts[n.node_type] += 1

    return ArchitectureGraphResult(
        repository_id=repository_id,
        version_id=version_id,
        commit_sha=commit_sha,
        nodes=kept_nodes,
        edges=kept_edges,
        modules=all_modules,
        node_type_counts=dict(sorted(type_counts.items())),
        total_nodes_available=total_available,
        truncated=truncated,
    )


async def get_node_details(
    version_id: uuid.UUID,
    node_id: uuid.UUID,
    db: AsyncSession,
) -> NodeDetailResult | None:
    """Return full architectural details, AST symbols, and direct incoming/outgoing edges for a node."""
    files, symbols_by_file, deps = await _load_snapshot_graph_inputs(version_id, db)
    all_nodes = _build_node_map(files, symbols_by_file)
    target_node = all_nodes.get(node_id)
    if target_node is None:
        return None

    edges = deduplicate_edges(deps, set(all_nodes.keys()))
    incoming: list[tuple[GraphEdgeData, GraphNodeData]] = []
    outgoing: list[tuple[GraphEdgeData, GraphNodeData]] = []
    node_str = str(node_id)

    for edge in edges:
        if edge.target == node_str:
            target_node.in_degree += 1
            src = all_nodes.get(uuid.UUID(edge.source))
            if src is not None:
                incoming.append((edge, src))
        elif edge.source == node_str:
            target_node.out_degree += 1
            tgt = all_nodes.get(uuid.UUID(edge.target))
            if tgt is not None:
                outgoing.append((edge, tgt))

    return NodeDetailResult(
        node=target_node,
        symbols=symbols_by_file.get(node_id, []),
        incoming_edges=incoming,
        outgoing_edges=outgoing,
    )
