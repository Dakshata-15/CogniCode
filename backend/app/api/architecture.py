"""Architecture Explorer and Change Impact Analysis API endpoints."""

from collections import defaultdict
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.retrieval import _resolve_target_version
from app.architecture.graph_builder import (
    GraphEdgeData,
    GraphNodeData,
    build_architecture_graph,
    get_node_details,
)
from app.database import get_db
from app.impact_analysis.analyzer import (
    ImpactPathStep,
    ImpactedComponent,
    analyze_change_impact,
    find_impact_paths,
)
from app.models.repository import IndexedFile, Repository, RepositoryVersion, Symbol
from app.schemas.architecture import (
    ArchitectureGraphResponse,
    ComponentOptionSchema,
    ConnectedEdgeSchema,
    DirectDependenciesResponse,
    GraphEdgeSchema,
    GraphNodeSchema,
    ImpactAnalysisRequest,
    ImpactPathStepSchema,
    ImpactPathsResponse,
    ImpactReportResponse,
    ImpactSummaryStats,
    ImpactedComponentSchema,
    NodeDetailResponse,
    RepositoryComponentsResponse,
)
from app.schemas.explorer import SymbolSummary
from app.schemas.repository import RepositoryVersionResponse

router = APIRouter(prefix="/repositories/{repo_id}", tags=["architecture", "impact-analysis"])


def _node_schema(n: GraphNodeData) -> GraphNodeSchema:
    return GraphNodeSchema(
        id=n.id,
        file_id=n.file_id,
        label=n.label,
        file_path=n.file_path,
        module=n.module,
        node_type=n.node_type,
        language=n.language,
        line_count=n.line_count,
        start_line=n.start_line,
        end_line=n.end_line,
        is_important=n.is_important,
        is_test=n.is_test,
        annotations=n.annotations,
        symbol_count=n.symbol_count,
        in_degree=n.in_degree,
        out_degree=n.out_degree,
    )


def _edge_schema(e: GraphEdgeData) -> GraphEdgeSchema:
    return GraphEdgeSchema(
        id=e.id,
        source=e.source,
        target=e.target,
        dependency_type=e.dependency_type,
        confidence=e.confidence,
        target_name=e.target_name,
        evidence_lines=e.evidence_lines,
        label=e.label,
    )


def _step_schema(s: ImpactPathStep) -> ImpactPathStepSchema:
    return ImpactPathStepSchema(
        from_node_id=s.from_node_id,
        from_label=s.from_label,
        from_file_path=s.from_file_path,
        to_node_id=s.to_node_id,
        to_label=s.to_label,
        to_file_path=s.to_file_path,
        dependency_type=s.dependency_type,
        confidence=s.confidence,
        evidence_lines=s.evidence_lines,
        explanation=s.explanation,
    )


def _impacted_schema(c: ImpactedComponent) -> ImpactedComponentSchema:
    return ImpactedComponentSchema(
        node=_node_schema(c.node),
        impact_level=c.impact_level,
        depth=c.depth,
        confidence=c.confidence,
        reason=c.reason,
        evidence_lines=c.evidence_lines,
        dependency_path=[_step_schema(s) for s in c.dependency_path],
    )


@router.get("/versions", response_model=list[RepositoryVersionResponse])
async def list_repository_versions(
    repo_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> list[RepositoryVersionResponse]:
    """List indexed snapshot versions for a repository."""
    repo = await db.scalar(select(Repository).where(Repository.id == repo_id))
    if repo is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Repository not found.")

    rows = list(
        (
            await db.scalars(
                select(RepositoryVersion)
                .where(RepositoryVersion.repository_id == repo_id)
                .order_by(RepositoryVersion.created_at.desc())
            )
        ).all()
    )
    return [RepositoryVersionResponse.model_validate(v) for v in rows]


@router.get("/architecture", response_model=ArchitectureGraphResponse)
async def get_architecture_graph(
    repo_id: uuid.UUID,
    version_id: uuid.UUID | None = Query(default=None),
    module: str | None = Query(default=None, max_length=255),
    node_type: str | None = Query(default=None, max_length=64),
    search: str | None = Query(default=None, max_length=200),
    include_tests: bool = Query(default=False),
    include_isolated: bool = Query(default=False),
    limit: int = Query(default=150, ge=1, le=300),
    db: AsyncSession = Depends(get_db),
) -> ArchitectureGraphResponse:
    """Build directed, deduplicated architecture graph for the selected repository snapshot."""
    version = await _resolve_target_version(repo_id, version_id, db)
    graph = await build_architecture_graph(
        repository_id=repo_id,
        version_id=version.id,
        commit_sha=version.commit_sha,
        db=db,
        module_filter=module,
        node_type_filter=node_type,
        search=search,
        include_tests=include_tests,
        include_isolated=include_isolated,
        limit=limit,
    )
    return ArchitectureGraphResponse(
        repository_id=graph.repository_id,
        version_id=graph.version_id,
        commit_sha=graph.commit_sha,
        nodes=[_node_schema(n) for n in graph.nodes],
        edges=[_edge_schema(e) for e in graph.edges],
        modules=graph.modules,
        node_type_counts=graph.node_type_counts,
        total_nodes_available=graph.total_nodes_available,
        truncated=graph.truncated,
    )


@router.get("/architecture/nodes/{node_id}", response_model=NodeDetailResponse)
async def read_architecture_node(
    repo_id: uuid.UUID,
    node_id: uuid.UUID,
    version_id: uuid.UUID | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
) -> NodeDetailResponse:
    """Return node metadata, AST symbols, and direct incoming/outgoing edges."""
    version = await _resolve_target_version(repo_id, version_id, db)
    detail = await get_node_details(version_id=version.id, node_id=node_id, db=db)
    if detail is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Architecture node not found in the selected repository snapshot.",
        )
    return NodeDetailResponse(
        repository_id=repo_id,
        version_id=version.id,
        node=_node_schema(detail.node),
        symbols=[SymbolSummary.model_validate(s) for s in detail.symbols],
        incoming_edges=[
            ConnectedEdgeSchema(edge=_edge_schema(e), peer=_node_schema(peer))
            for e, peer in detail.incoming_edges
        ],
        outgoing_edges=[
            ConnectedEdgeSchema(edge=_edge_schema(e), peer=_node_schema(peer))
            for e, peer in detail.outgoing_edges
        ],
    )


@router.get("/architecture/nodes/{node_id}/dependencies", response_model=DirectDependenciesResponse)
async def read_node_direct_dependencies(
    repo_id: uuid.UUID,
    node_id: uuid.UUID,
    version_id: uuid.UUID | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
) -> DirectDependenciesResponse:
    """Return direct outgoing dependencies and direct incoming dependents for a node."""
    version = await _resolve_target_version(repo_id, version_id, db)
    detail = await get_node_details(version_id=version.id, node_id=node_id, db=db)
    if detail is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Architecture node not found in the selected repository snapshot.",
        )
    return DirectDependenciesResponse(
        repository_id=repo_id,
        version_id=version.id,
        node=_node_schema(detail.node),
        direct_dependencies=[
            ConnectedEdgeSchema(edge=_edge_schema(e), peer=_node_schema(peer))
            for e, peer in detail.outgoing_edges
        ],
        direct_dependents=[
            ConnectedEdgeSchema(edge=_edge_schema(e), peer=_node_schema(peer))
            for e, peer in detail.incoming_edges
        ],
    )


@router.get("/components", response_model=RepositoryComponentsResponse)
async def list_impact_components(
    repo_id: uuid.UUID,
    version_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=250, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
) -> RepositoryComponentsResponse:
    """Return indexed files and top-level symbols for selecting an impact analysis target."""
    version = await _resolve_target_version(repo_id, version_id, db)
    files = list(
        (
            await db.scalars(
                select(IndexedFile)
                .where(IndexedFile.version_id == version.id)
                .order_by(IndexedFile.file_path.asc())
                .limit(limit)
            )
        ).all()
    )
    file_ids = [f.id for f in files]
    symbols_by_file: dict[uuid.UUID, list[Symbol]] = defaultdict(list)
    if file_ids:
        syms = list(
            (
                await db.scalars(
                    select(Symbol)
                    .where(
                        Symbol.version_id == version.id,
                        Symbol.file_id.in_(file_ids),
                    )
                    .order_by(Symbol.start_line.asc())
                )
            ).all()
        )
        for s in syms:
            symbols_by_file[s.file_id].append(s)

    components: list[ComponentOptionSchema] = []
    for f in files:
        f_syms = symbols_by_file.get(f.id, [])
        top_syms = [s for s in f_syms if s.parent_symbol_id is None]
        label = top_syms[0].name if top_syms else f.file_path.rsplit("/", 1)[-1]
        node_type = top_syms[0].symbol_type.value if top_syms else "FILE"
        components.append(
            ComponentOptionSchema(
                node_id=f.id,
                file_path=f.file_path,
                label=label,
                node_type=node_type,
                language=f.language,
                symbols=[SymbolSummary.model_validate(s) for s in f_syms],
            )
        )

    return RepositoryComponentsResponse(
        repository_id=repo_id,
        version_id=version.id,
        commit_sha=version.commit_sha,
        components=components,
    )


@router.post("/impact-analysis", response_model=ImpactReportResponse)
async def run_impact_analysis(
    repo_id: uuid.UUID,
    payload: ImpactAnalysisRequest,
    db: AsyncSession = Depends(get_db),
) -> ImpactReportResponse:
    """Analyze direct and transitive static change impact for a file or symbol."""
    if payload.node_id is None and not payload.file_path and payload.symbol_id is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Provide node_id, file_path, or symbol_id to run impact analysis.",
        )

    version = await _resolve_target_version(repo_id, payload.version_id, db)
    report = await analyze_change_impact(
        repository_id=repo_id,
        version_id=version.id,
        commit_sha=version.commit_sha,
        db=db,
        node_id=payload.node_id,
        file_path=payload.file_path,
        symbol_id=payload.symbol_id,
        max_depth=payload.max_depth,
        max_results=payload.max_results,
    )
    if report is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Requested target file or symbol was not found in this repository snapshot.",
        )

    return ImpactReportResponse(
        repository_id=report.repository_id,
        version_id=report.version_id,
        commit_sha=report.commit_sha,
        target_node=_node_schema(report.target_node),
        target_symbol=(
            SymbolSummary.model_validate(report.target_symbol)
            if report.target_symbol is not None
            else None
        ),
        summary=ImpactSummaryStats(
            direct_dependents_count=len(report.direct_dependents),
            indirect_impacts_count=len(report.indirect_impacts),
            related_tests_count=len(report.related_tests),
            outgoing_dependencies_count=len(report.outgoing_dependencies),
            affected_modules_count=len(report.affected_modules),
            cycles_detected=report.cycles_detected,
            max_depth_reached=report.max_depth_reached,
            truncated=report.truncated,
        ),
        direct_dependents=[_impacted_schema(c) for c in report.direct_dependents],
        indirect_impacts=[_impacted_schema(c) for c in report.indirect_impacts],
        related_tests=[_impacted_schema(c) for c in report.related_tests],
        outgoing_dependencies=[
            ConnectedEdgeSchema(edge=_edge_schema(e), peer=_node_schema(peer))
            for e, peer in report.outgoing_dependencies
        ],
        affected_modules=report.affected_modules,
        limitations=report.limitations,
    )


@router.get("/impact-analysis/paths", response_model=ImpactPathsResponse)
async def get_detailed_impact_paths(
    repo_id: uuid.UUID,
    target_id: uuid.UUID = Query(...),
    affected_id: uuid.UUID = Query(...),
    version_id: uuid.UUID | None = Query(default=None),
    max_depth: int = Query(default=6, ge=1, le=8),
    db: AsyncSession = Depends(get_db),
) -> ImpactPathsResponse:
    """Return bounded simple dependency paths from an affected component to the target component."""
    version = await _resolve_target_version(repo_id, version_id, db)
    paths = await find_impact_paths(
        version_id=version.id,
        target_node_id=target_id,
        affected_node_id=affected_id,
        db=db,
        max_depth=max_depth,
    )
    if paths is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Target or affected node not found in the selected snapshot.",
        )

    return ImpactPathsResponse(
        repository_id=repo_id,
        version_id=version.id,
        target_node_id=target_id,
        affected_node_id=affected_id,
        paths=[[_step_schema(step) for step in path] for path in paths],
    )
