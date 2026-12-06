"""Pydantic schemas for Architecture Explorer and Change Impact Analysis."""

from typing import Literal
import uuid

from pydantic import BaseModel, Field

from app.models.enums import DependencyConfidence, DependencyType
from app.schemas.explorer import SymbolSummary


class GraphNodeSchema(BaseModel):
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
    annotations: list[str] = Field(default_factory=list)
    symbol_count: int = 0
    in_degree: int = 0
    out_degree: int = 0


class GraphEdgeSchema(BaseModel):
    id: str
    source: str
    target: str
    dependency_type: DependencyType
    confidence: DependencyConfidence
    target_name: str
    evidence_lines: list[int] = Field(default_factory=list)
    label: str


class ArchitectureGraphResponse(BaseModel):
    repository_id: uuid.UUID
    version_id: uuid.UUID
    commit_sha: str
    nodes: list[GraphNodeSchema]
    edges: list[GraphEdgeSchema]
    modules: list[str]
    node_type_counts: dict[str, int]
    total_nodes_available: int
    truncated: bool


class ConnectedEdgeSchema(BaseModel):
    edge: GraphEdgeSchema
    peer: GraphNodeSchema


class NodeDetailResponse(BaseModel):
    repository_id: uuid.UUID
    version_id: uuid.UUID
    node: GraphNodeSchema
    symbols: list[SymbolSummary] = Field(default_factory=list)
    incoming_edges: list[ConnectedEdgeSchema] = Field(default_factory=list)
    outgoing_edges: list[ConnectedEdgeSchema] = Field(default_factory=list)


class DirectDependenciesResponse(BaseModel):
    repository_id: uuid.UUID
    version_id: uuid.UUID
    node: GraphNodeSchema
    direct_dependencies: list[ConnectedEdgeSchema] = Field(default_factory=list)
    direct_dependents: list[ConnectedEdgeSchema] = Field(default_factory=list)


class ImpactAnalysisRequest(BaseModel):
    target_type: Literal["file", "symbol"] = "file"
    node_id: uuid.UUID | None = None
    file_path: str | None = Field(default=None, max_length=1000)
    symbol_id: uuid.UUID | None = None
    version_id: uuid.UUID | None = None
    max_depth: int = Field(default=4, ge=1, le=8)
    max_results: int = Field(default=100, ge=1, le=300)


class ImpactPathStepSchema(BaseModel):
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


class ImpactedComponentSchema(BaseModel):
    node: GraphNodeSchema
    impact_level: str
    depth: int
    confidence: DependencyConfidence
    reason: str
    evidence_lines: list[int] = Field(default_factory=list)
    dependency_path: list[ImpactPathStepSchema] = Field(default_factory=list)


class ImpactSummaryStats(BaseModel):
    direct_dependents_count: int
    indirect_impacts_count: int
    related_tests_count: int
    outgoing_dependencies_count: int
    affected_modules_count: int
    cycles_detected: int
    max_depth_reached: int
    truncated: bool


class ImpactReportResponse(BaseModel):
    repository_id: uuid.UUID
    version_id: uuid.UUID
    commit_sha: str
    target_node: GraphNodeSchema
    target_symbol: SymbolSummary | None = None
    summary: ImpactSummaryStats
    direct_dependents: list[ImpactedComponentSchema]
    indirect_impacts: list[ImpactedComponentSchema]
    related_tests: list[ImpactedComponentSchema]
    outgoing_dependencies: list[ConnectedEdgeSchema]
    affected_modules: list[str]
    limitations: list[str]


class ImpactPathsResponse(BaseModel):
    repository_id: uuid.UUID
    version_id: uuid.UUID
    target_node_id: uuid.UUID
    affected_node_id: uuid.UUID
    paths: list[list[ImpactPathStepSchema]]


class ComponentOptionSchema(BaseModel):
    node_id: uuid.UUID
    file_path: str
    label: str
    node_type: str
    language: str
    symbols: list[SymbolSummary] = Field(default_factory=list)


class RepositoryComponentsResponse(BaseModel):
    repository_id: uuid.UUID
    version_id: uuid.UUID
    commit_sha: str
    components: list[ComponentOptionSchema]
