"""BFS-based reverse dependency traversal and static change impact estimation."""

from collections import defaultdict, deque
from dataclasses import dataclass, field
from pathlib import PurePosixPath
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.architecture.graph_builder import (
    GraphEdgeData,
    GraphNodeData,
    _build_node_map,
    _load_snapshot_graph_inputs,
    deduplicate_edges,
)
from app.models.enums import DependencyConfidence, DependencyType
from app.models.repository import Symbol

_STATIC_ANALYSIS_LIMITATIONS = [
    "This report is a static-analysis impact estimate based on extracted imports, inheritance, and dependency-injection edges.",
    "Static analysis does not guarantee runtime execution paths or breakage, and may miss dynamic reflection, configuration-driven bean wiring, or cross-service HTTP/message contracts.",
    "Confirmed direct dependencies (depth 1) are distinguished from potential transitive downstream impacts (depth >= 2) and naming-inferred test candidates.",
]


@dataclass(slots=True)
class ImpactPathStep:
    from_node_id: str
    from_label: str
    from_file_path: str
    to_node_id: str
    to_label: str
    to_file_path: str
    dependency_type: DependencyType
    confidence: DependencyConfidence
    evidence_lines: list[int]
    explanation: str


@dataclass(slots=True)
class ImpactedComponent:
    node: GraphNodeData
    impact_level: str  # "DIRECT" | "INDIRECT" | "TEST_VERIFIED" | "TEST_INFERRED"
    depth: int
    confidence: DependencyConfidence
    reason: str
    evidence_lines: list[int]
    dependency_path: list[ImpactPathStep]


@dataclass(slots=True)
class ImpactAnalysisResult:
    repository_id: uuid.UUID
    version_id: uuid.UUID
    commit_sha: str
    target_node: GraphNodeData
    target_symbol: Symbol | None
    direct_dependents: list[ImpactedComponent] = field(default_factory=list)
    indirect_impacts: list[ImpactedComponent] = field(default_factory=list)
    related_tests: list[ImpactedComponent] = field(default_factory=list)
    outgoing_dependencies: list[tuple[GraphEdgeData, GraphNodeData]] = field(default_factory=list)
    affected_modules: list[str] = field(default_factory=list)
    cycles_detected: int = 0
    max_depth_reached: int = 0
    truncated: bool = False
    limitations: list[str] = field(default_factory=lambda: list(_STATIC_ANALYSIS_LIMITATIONS))


def _format_edge_reason(
    dependent: GraphNodeData,
    target: GraphNodeData,
    edge: GraphEdgeData,
) -> str:
    lines_str = ", ".join(f"L{ln}" for ln in edge.evidence_lines[:5])
    if len(edge.evidence_lines) > 5:
        lines_str += ", ..."
    verb_map = {
        DependencyType.INJECTS: "injects",
        DependencyType.EXTENDS: "extends",
        DependencyType.IMPLEMENTS: "implements",
        DependencyType.IMPORT: "imports",
        DependencyType.CALL: "calls",
        DependencyType.HTTP_ROUTE: "routes to",
        DependencyType.DATA_ACCESS: "accesses",
        DependencyType.TYPE_REFERENCE: "references",
    }
    verb = verb_map.get(edge.dependency_type, "depends on")
    return f"{dependent.label} {verb} {target.label} ({lines_str})"


def _find_inferred_test_candidates(
    target: GraphNodeData,
    all_nodes: dict[uuid.UUID, GraphNodeData],
    already_found_ids: set[uuid.UUID],
) -> list[ImpactedComponent]:
    """Identify likely related test files by naming/package convention (explicitly marked INFERRED)."""
    target_stem = PurePosixPath(target.file_path).stem.lower()
    target_label = target.label.lower()
    inferred: list[ImpactedComponent] = []

    for node in all_nodes.values():
        if not node.is_test or node.file_id in already_found_ids or node.file_id == target.file_id:
            continue
        test_stem = PurePosixPath(node.file_path).stem.lower()
        if target_stem and (
            test_stem == f"{target_stem}test"
            or test_stem == f"{target_stem}tests"
            or test_stem == f"test_{target_stem}"
            or (len(target_label) >= 4 and target_label in test_stem)
        ):
            inferred.append(
                ImpactedComponent(
                    node=node,
                    impact_level="TEST_INFERRED",
                    depth=1,
                    confidence=DependencyConfidence.INFERRED,
                    reason=(
                        f"Inferred naming match: test file '{PurePosixPath(node.file_path).name}' "
                        f"matches target '{target.label}' (no explicit import edge required in same package)."
                    ),
                    evidence_lines=[],
                    dependency_path=[],
                )
            )
    return inferred


async def analyze_change_impact(
    repository_id: uuid.UUID,
    version_id: uuid.UUID,
    commit_sha: str,
    db: AsyncSession,
    node_id: uuid.UUID | None = None,
    file_path: str | None = None,
    symbol_id: uuid.UUID | None = None,
    max_depth: int = 4,
    max_results: int = 100,
) -> ImpactAnalysisResult | None:
    """Execute cycle-safe BFS reverse-dependency analysis for a selected file or symbol."""
    files, symbols_by_file, deps = await _load_snapshot_graph_inputs(version_id, db)
    all_nodes = _build_node_map(files, symbols_by_file)

    selected_symbol: Symbol | None = None
    target_file_id: uuid.UUID | None = node_id

    if symbol_id is not None:
        for file_syms in symbols_by_file.values():
            for sym in file_syms:
                if sym.id == symbol_id:
                    selected_symbol = sym
                    target_file_id = sym.file_id
                    break
            if selected_symbol is not None:
                break
        if selected_symbol is None:
            return None
    elif target_file_id is None and file_path is not None:
        clean_path = file_path.strip().lstrip("/")
        for fid, node in all_nodes.items():
            if node.file_path == clean_path:
                target_file_id = fid
                break

    if target_file_id is None or target_file_id not in all_nodes:
        return None

    target_node = all_nodes[target_file_id]
    edges = deduplicate_edges(deps, set(all_nodes.keys()))

    # Build adjacency maps
    reverse_adj: dict[uuid.UUID, list[GraphEdgeData]] = defaultdict(list)
    forward_adj: dict[uuid.UUID, list[GraphEdgeData]] = defaultdict(list)
    for edge in edges:
        src_id = uuid.UUID(edge.source)
        tgt_id = uuid.UUID(edge.target)
        reverse_adj[tgt_id].append(edge)
        forward_adj[src_id].append(edge)

    for e_list in reverse_adj.values():
        e_list.sort(key=lambda e: (all_nodes[uuid.UUID(e.source)].file_path, e.dependency_type.value))

    outgoing: list[tuple[GraphEdgeData, GraphNodeData]] = []
    for edge in forward_adj.get(target_file_id, []):
        tgt_node = all_nodes.get(uuid.UUID(edge.target))
        if tgt_node is not None:
            outgoing.append((edge, tgt_node))

    # BFS over reverse edges: target <- dependent_1 <- dependent_2
    visited: set[uuid.UUID] = {target_file_id}
    queue: deque[tuple[uuid.UUID, int, list[ImpactPathStep]]] = deque([(target_file_id, 0, [])])

    direct_dependents: list[ImpactedComponent] = []
    indirect_impacts: list[ImpactedComponent] = []
    related_tests: list[ImpactedComponent] = []
    cycles_detected = 0
    max_depth_reached = 0
    truncated = False
    total_collected = 0

    while queue:
        current_id, depth, path_so_far = queue.popleft()
        if depth >= max_depth:
            continue

        current_node = all_nodes[current_id]
        for edge in reverse_adj.get(current_id, []):
            dep_id = uuid.UUID(edge.source)
            if dep_id in visited:
                if dep_id != current_id:
                    cycles_detected += 1
                continue

            if total_collected >= max_results:
                truncated = True
                break

            visited.add(dep_id)
            dep_node = all_nodes[dep_id]
            next_depth = depth + 1
            max_depth_reached = max(max_depth_reached, next_depth)

            step = ImpactPathStep(
                from_node_id=dep_node.id,
                from_label=dep_node.label,
                from_file_path=dep_node.file_path,
                to_node_id=current_node.id,
                to_label=current_node.label,
                to_file_path=current_node.file_path,
                dependency_type=edge.dependency_type,
                confidence=edge.confidence,
                evidence_lines=list(edge.evidence_lines),
                explanation=_format_edge_reason(dep_node, current_node, edge),
            )
            full_path = [step, *path_so_far]
            total_collected += 1

            if dep_node.is_test:
                related_tests.append(
                    ImpactedComponent(
                        node=dep_node,
                        impact_level="TEST_VERIFIED",
                        depth=next_depth,
                        confidence=edge.confidence,
                        reason=step.explanation,
                        evidence_lines=list(edge.evidence_lines),
                        dependency_path=full_path,
                    )
                )
            elif next_depth == 1:
                direct_dependents.append(
                    ImpactedComponent(
                        node=dep_node,
                        impact_level="DIRECT",
                        depth=1,
                        confidence=edge.confidence,
                        reason=step.explanation,
                        evidence_lines=list(edge.evidence_lines),
                        dependency_path=full_path,
                    )
                )
            else:
                indirect_impacts.append(
                    ImpactedComponent(
                        node=dep_node,
                        impact_level="INDIRECT",
                        depth=next_depth,
                        confidence=edge.confidence,
                        reason=(
                            f"Potential transitive downstream impact ({next_depth} hops) via "
                            + " -> ".join(s.from_label for s in full_path)
                            + f" -> {target_node.label}"
                        ),
                        evidence_lines=list(edge.evidence_lines),
                        dependency_path=full_path,
                    )
                )

            queue.append((dep_id, next_depth, full_path))

        if truncated:
            break

    # Add naming/package-inferred test candidates not already caught by static edges
    inferred_tests = _find_inferred_test_candidates(target_node, all_nodes, visited)
    related_tests.extend(inferred_tests)

    affected_modules = sorted(
        {
            comp.node.module
            for comp in [*direct_dependents, *indirect_impacts]
        }
    )

    return ImpactAnalysisResult(
        repository_id=repository_id,
        version_id=version_id,
        commit_sha=commit_sha,
        target_node=target_node,
        target_symbol=selected_symbol,
        direct_dependents=direct_dependents,
        indirect_impacts=indirect_impacts,
        related_tests=related_tests,
        outgoing_dependencies=outgoing,
        affected_modules=affected_modules,
        cycles_detected=cycles_detected,
        max_depth_reached=max_depth_reached,
        truncated=truncated,
    )


async def find_impact_paths(
    version_id: uuid.UUID,
    target_node_id: uuid.UUID,
    affected_node_id: uuid.UUID,
    db: AsyncSession,
    max_depth: int = 6,
    max_paths: int = 10,
) -> list[list[ImpactPathStep]] | None:
    """Find bounded simple dependency paths from affected_node_id to target_node_id."""
    files, symbols_by_file, deps = await _load_snapshot_graph_inputs(version_id, db)
    all_nodes = _build_node_map(files, symbols_by_file)
    if target_node_id not in all_nodes or affected_node_id not in all_nodes:
        return None

    edges = deduplicate_edges(deps, set(all_nodes.keys()))
    forward_adj: dict[uuid.UUID, list[GraphEdgeData]] = defaultdict(list)
    for edge in edges:
        forward_adj[uuid.UUID(edge.source)].append(edge)

    found_paths: list[list[ImpactPathStep]] = []
    # BFS over simple paths starting at affected_node_id -> ... -> target_node_id
    queue: deque[tuple[uuid.UUID, set[uuid.UUID], list[ImpactPathStep]]] = deque(
        [(affected_node_id, {affected_node_id}, [])]
    )

    while queue and len(found_paths) < max_paths:
        curr_id, seen, steps = queue.popleft()
        if len(steps) >= max_depth:
            continue
        curr_node = all_nodes[curr_id]
        for edge in forward_adj.get(curr_id, []):
            nxt_id = uuid.UUID(edge.target)
            if nxt_id in seen:
                continue
            nxt_node = all_nodes[nxt_id]
            step = ImpactPathStep(
                from_node_id=curr_node.id,
                from_label=curr_node.label,
                from_file_path=curr_node.file_path,
                to_node_id=nxt_node.id,
                to_label=nxt_node.label,
                to_file_path=nxt_node.file_path,
                dependency_type=edge.dependency_type,
                confidence=edge.confidence,
                evidence_lines=list(edge.evidence_lines),
                explanation=_format_edge_reason(curr_node, nxt_node, edge),
            )
            new_steps = [*steps, step]
            if nxt_id == target_node_id:
                found_paths.append(new_steps)
                if len(found_paths) >= max_paths:
                    break
            else:
                queue.append((nxt_id, seen | {nxt_id}, new_steps))

    return found_paths
