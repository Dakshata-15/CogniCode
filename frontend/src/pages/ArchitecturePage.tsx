import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import dagre from "@dagrejs/dagre";
import {
  Background,
  Controls,
  Handle,
  MarkerType,
  MiniMap,
  Position,
  ReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import {
  AlertTriangle,
  ExternalLink,
  Filter,
  Network,
  Search,
  Zap,
} from "lucide-react";
import { apiClient } from "../services/api";
import type {
  ArchitectureGraphResponse,
  GraphNode,
  NodeDetailResponse,
  Repository,
  RepositoryVersion,
} from "../types/api";

type ArchNodeData = GraphNode &
  Record<string, unknown> & {
    highlighted?: boolean;
    dimmed?: boolean;
  };

type ArchFlowNode = Node<ArchNodeData, "architecture">;

const NODE_TYPE_STYLES: Record<string, { badge: string; border: string }> = {
  CONTROLLER: {
    badge: "bg-violet-500/20 text-violet-300 border-violet-500/40",
    border: "border-violet-500/60",
  },
  SERVICE: {
    badge: "bg-cyan-500/20 text-cyan-300 border-cyan-500/40",
    border: "border-cyan-500/60",
  },
  REPOSITORY: {
    badge: "bg-emerald-500/20 text-emerald-300 border-emerald-500/40",
    border: "border-emerald-500/60",
  },
  ENTITY: {
    badge: "bg-amber-500/20 text-amber-300 border-amber-500/40",
    border: "border-amber-500/60",
  },
  INTERFACE: {
    badge: "bg-indigo-500/20 text-indigo-300 border-indigo-500/40",
    border: "border-indigo-500/50",
  },
  TEST: {
    badge: "bg-slate-500/20 text-slate-300 border-slate-500/40",
    border: "border-slate-500/50",
  },
  DEFAULT: {
    badge: "bg-surface-2 text-ink-secondary border-border-subtle",
    border: "border-border-subtle",
  },
};

function ArchitectureNode({ data, selected }: NodeProps<ArchFlowNode>) {
  const style = NODE_TYPE_STYLES[data.node_type] ?? NODE_TYPE_STYLES.DEFAULT;
  return (
    <div
      className={`w-[210px] rounded-lg border bg-surface-1 px-3 py-2.5 shadow-sm transition-opacity ${
        selected
          ? "border-accent-violet ring-2 ring-accent-violet/40"
          : data.highlighted
            ? "border-accent-cyan ring-1 ring-accent-cyan/40"
            : style.border
      } ${data.dimmed ? "opacity-35" : "opacity-100"}`}
    >
      <Handle type="target" position={Position.Top} className="!bg-accent-cyan !w-2 !h-2" />
      <div className="flex items-center justify-between gap-1.5 mb-1">
        <span className={`rounded border px-1.5 py-0.5 text-[9px] font-mono font-semibold ${style.badge}`}>
          {data.node_type}
        </span>
        <span className="text-[10px] font-mono text-ink-muted">
          in:{data.in_degree} · out:{data.out_degree}
        </span>
      </div>
      <div className="font-mono text-xs font-semibold text-ink-primary truncate" title={data.label}>
        {data.label}
      </div>
      <div className="font-mono text-[10px] text-ink-muted truncate mt-0.5" title={data.file_path}>
        {data.module}
      </div>
      <Handle type="source" position={Position.Bottom} className="!bg-accent-violet !w-2 !h-2" />
    </div>
  );
}

const NODE_TYPES = { architecture: ArchitectureNode };

function layoutGraph(
  graph: ArchitectureGraphResponse,
  selectedNodeId: string | null
): { nodes: ArchFlowNode[]; edges: Edge[] } {
  const dagreGraph = new dagre.graphlib.Graph();
  dagreGraph.setDefaultEdgeLabel(() => ({}));
  dagreGraph.setGraph({ rankdir: "TB", nodesep: 42, ranksep: 72 });

  for (const n of graph.nodes) {
    dagreGraph.setNode(n.id, { width: 215, height: 78 });
  }
  for (const e of graph.edges) {
    dagreGraph.setEdge(e.source, e.target);
  }
  dagre.layout(dagreGraph);

  const connectedIds = new Set<string>();
  if (selectedNodeId) {
    connectedIds.add(selectedNodeId);
    for (const e of graph.edges) {
      if (e.source === selectedNodeId) connectedIds.add(e.target);
      if (e.target === selectedNodeId) connectedIds.add(e.source);
    }
  }

  const nodes: ArchFlowNode[] = graph.nodes.map((n) => {
    const pos = dagreGraph.node(n.id) ?? { x: 0, y: 0 };
    return {
      id: n.id,
      type: "architecture",
      position: { x: pos.x - 107, y: pos.y - 39 },
      data: {
        ...n,
        highlighted: Boolean(selectedNodeId && connectedIds.has(n.id) && n.id !== selectedNodeId),
        dimmed: Boolean(selectedNodeId && !connectedIds.has(n.id)),
      },
    };
  });

  const edges: Edge[] = graph.edges.map((e) => {
    const isConnected =
      !selectedNodeId || e.source === selectedNodeId || e.target === selectedNodeId;
    const isInferred = e.confidence === "INFERRED";
    return {
      id: e.id,
      source: e.source,
      target: e.target,
      label: e.label,
      animated: Boolean(selectedNodeId && isConnected && !isInferred),
      markerEnd: {
        type: MarkerType.ArrowClosed,
        width: 14,
        height: 14,
        color: isInferred ? "#94a3b8" : isConnected ? "#8b5cf6" : "#475569",
      },
      style: {
        stroke: isInferred ? "#94a3b8" : isConnected ? "#8b5cf6" : "#475569",
        strokeWidth: selectedNodeId && isConnected ? 2 : 1.3,
        strokeDasharray: isInferred ? "5 4" : undefined,
        opacity: isConnected ? 1 : 0.2,
      },
      labelStyle: {
        fill: "#94a3b8",
        fontSize: 9,
        fontFamily: "monospace",
      },
      labelBgStyle: {
        fill: "#12151c",
        fillOpacity: 0.85,
      },
    };
  });

  return { nodes, edges };
}

export function ArchitecturePage() {
  const [searchParams] = useSearchParams();
  const [repos, setRepos] = useState<Repository[]>([]);
  const [versions, setVersions] = useState<RepositoryVersion[]>([]);
  const [selectedRepoId, setSelectedRepoId] = useState(searchParams.get("repo") ?? "");
  const [selectedVersionId, setSelectedVersionId] = useState("");
  const [moduleFilter, setModuleFilter] = useState("");
  const [typeFilter, setTypeFilter] = useState("");
  const [search, setSearch] = useState("");
  const [includeTests, setIncludeTests] = useState(false);
  const [includeIsolated, setIncludeIsolated] = useState(false);

  const [graphData, setGraphData] = useState<ArchitectureGraphResponse | null>(null);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [nodeDetail, setNodeDetail] = useState<NodeDetailResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const completedRepos = useMemo(
    () =>
      repos.filter(
        (r) =>
          r.active_version_id !== null ||
          r.latest_version?.status === "COMPLETED" ||
          r.latest_version?.status === "READY"
      ),
    [repos]
  );

  useEffect(() => {
    apiClient
      .listRepositories()
      .then((res) => {
        setRepos(res.items);
        if (!selectedRepoId) {
          const ready = res.items.find(
            (r) =>
              r.active_version_id !== null ||
              r.latest_version?.status === "COMPLETED" ||
              r.latest_version?.status === "READY"
          );
          if (ready) setSelectedRepoId(ready.id);
        }
      })
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load repositories."));
  }, []);

  useEffect(() => {
    if (!selectedRepoId) {
      setVersions([]);
      setSelectedVersionId("");
      return;
    }
    apiClient
      .listRepositoryVersions(selectedRepoId)
      .then((vers) => {
        const completed = vers.filter((v) => v.status === "COMPLETED" || v.status === "READY");
        setVersions(completed);
        const repo = repos.find((r) => r.id === selectedRepoId);
        setSelectedVersionId(repo?.active_version_id ?? completed[0]?.id ?? "");
      })
      .catch(() => setVersions([]));
  }, [selectedRepoId, repos]);

  useEffect(() => {
    if (!selectedRepoId) {
      setGraphData(null);
      return;
    }
    let active = true;
    setLoading(true);
    setError(null);
    setSelectedNodeId(null);
    setNodeDetail(null);

    apiClient
      .getArchitectureGraph(selectedRepoId, {
        versionId: selectedVersionId || undefined,
        module: moduleFilter || undefined,
        nodeType: typeFilter || undefined,
        search: search.trim() || undefined,
        includeTests,
        includeIsolated,
      })
      .then((data) => {
        if (!active) return;
        setGraphData(data);
      })
      .catch((err) => {
        if (!active) return;
        setGraphData(null);
        setError(err instanceof Error ? err.message : "Failed to load architecture graph.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
    };
  }, [selectedRepoId, selectedVersionId, moduleFilter, typeFilter, search, includeTests, includeIsolated]);

  useEffect(() => {
    if (!selectedRepoId || !selectedNodeId) {
      setNodeDetail(null);
      return;
    }
    let active = true;
    setLoadingDetail(true);
    apiClient
      .getArchitectureNodeDetail(selectedRepoId, selectedNodeId, selectedVersionId || undefined)
      .then((detail) => {
        if (active) setNodeDetail(detail);
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : "Failed to load node details.");
      })
      .finally(() => {
        if (active) setLoadingDetail(false);
      });
    return () => {
      active = false;
    };
  }, [selectedRepoId, selectedNodeId, selectedVersionId]);

  const flow = useMemo(() => {
    if (!graphData) return { nodes: [], edges: [] };
    return layoutGraph(graphData, selectedNodeId);
  }, [graphData, selectedNodeId]);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Architecture Explorer</h1>
          <p className="text-xs text-ink-secondary mt-0.5">
            Static AST dependency graph distinguishing verified static edges from inferred relationships.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            value={selectedRepoId}
            onChange={(e) => {
              setSelectedRepoId(e.target.value);
              setModuleFilter("");
              setTypeFilter("");
            }}
            className="rounded-md border border-border-subtle bg-surface-1 px-3 py-1.5 text-xs font-mono focus:border-accent-violet focus:outline-none"
          >
            <option value="">Select repository...</option>
            {completedRepos.map((r) => (
              <option key={r.id} value={r.id}>
                {r.owner}/{r.name}
              </option>
            ))}
          </select>

          {versions.length > 0 && (
            <select
              value={selectedVersionId}
              onChange={(e) => setSelectedVersionId(e.target.value)}
              className="rounded-md border border-border-subtle bg-surface-1 px-2.5 py-1.5 text-xs font-mono focus:border-accent-violet focus:outline-none"
            >
              {versions.map((v) => (
                <option key={v.id} value={v.id}>
                  {v.commit_sha.slice(0, 8)}
                </option>
              ))}
            </select>
          )}
        </div>
      </div>

      {/* Filters & Legend */}
      <div className="rounded-lg border border-border-subtle bg-surface-1 p-3 flex flex-wrap items-center justify-between gap-3 text-xs">
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative flex items-center">
            <Search className="h-3.5 w-3.5 text-ink-muted absolute left-2.5 pointer-events-none" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Filter nodes..."
              className="w-44 rounded-md border border-border-subtle bg-surface-0 pl-8 pr-2.5 py-1.5 text-xs focus:border-accent-violet focus:outline-none"
            />
          </div>

          <select
            value={typeFilter}
            onChange={(e) => setTypeFilter(e.target.value)}
            className="rounded-md border border-border-subtle bg-surface-0 px-2.5 py-1.5 text-xs font-mono"
          >
            <option value="">All types</option>
            {["CONTROLLER", "SERVICE", "REPOSITORY", "ENTITY", "INTERFACE", "CLASS", "FUNCTION", "TEST", "MODULE"].map(
              (t) => (
                <option key={t} value={t}>
                  {t}
                </option>
              )
            )}
          </select>

          <select
            value={moduleFilter}
            onChange={(e) => setModuleFilter(e.target.value)}
            className="max-w-[220px] rounded-md border border-border-subtle bg-surface-0 px-2.5 py-1.5 text-xs font-mono"
          >
            <option value="">All modules</option>
            {(graphData?.modules ?? []).map((m) => (
              <option key={m} value={m}>
                {m}
              </option>
            ))}
          </select>

          <label className="inline-flex items-center gap-1.5 text-ink-secondary cursor-pointer px-1">
            <input
              type="checkbox"
              checked={includeTests}
              onChange={(e) => setIncludeTests(e.target.checked)}
              className="accent-accent-violet"
            />
            Tests
          </label>

          <label className="inline-flex items-center gap-1.5 text-ink-secondary cursor-pointer px-1">
            <input
              type="checkbox"
              checked={includeIsolated}
              onChange={(e) => setIncludeIsolated(e.target.checked)}
              className="accent-accent-violet"
            />
            Isolated
          </label>
        </div>

        <div className="flex flex-wrap items-center gap-3 text-[11px] text-ink-muted">
          <span className="inline-flex items-center gap-1">
            <span className="h-0.5 w-4 bg-accent-violet inline-block" />
            Verified Static
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="h-0.5 w-4 border-t border-dashed border-slate-400 inline-block" />
            Inferred
          </span>
          {graphData && (
            <span className="font-mono text-ink-secondary">
              {graphData.nodes.length} nodes · {graphData.edges.length} edges
            </span>
          )}
        </div>
      </div>

      {graphData?.truncated && (
        <div className="flex items-center gap-2 rounded-md border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-300">
          <Filter className="h-3.5 w-3.5 shrink-0" />
          <span>
            Showing top {graphData.nodes.length} of {graphData.total_nodes_available} matching nodes. Narrow your module or type filters to focus.
          </span>
        </div>
      )}

      {error && (
        <div className="flex items-center gap-2 rounded-md border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-300">
          <AlertTriangle className="h-4 w-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        {/* React Flow Canvas */}
        <div className="lg:col-span-8 h-[68vh] rounded-lg border border-border-subtle bg-surface-1 overflow-hidden relative">
          {loading ? (
            <div className="h-full flex items-center justify-center text-xs text-ink-secondary">
              Building static architecture graph...
            </div>
          ) : !graphData || graphData.nodes.length === 0 ? (
            <div className="h-full flex flex-col items-center justify-center p-8 text-center space-y-2">
              <Network className="h-8 w-8 text-ink-muted" />
              <div className="text-sm font-medium">No graph components match the current filters</div>
              <p className="text-xs text-ink-muted max-w-md">
                Select an indexed repository or relax the module/type filters to inspect AST components and static dependency edges.
              </p>
            </div>
          ) : (
            <ReactFlow
              nodes={flow.nodes}
              edges={flow.edges}
              nodeTypes={NODE_TYPES}
              fitView
              onNodeClick={(_evt, node) => setSelectedNodeId(node.id)}
              onPaneClick={() => setSelectedNodeId(null)}
            >
              <Background gap={18} size={1} />
              <Controls />
              <MiniMap
                pannable
                zoomable
                nodeColor={() => "#8b5cf6"}
                maskColor="rgba(11, 13, 18, 0.7)"
              />
            </ReactFlow>
          )}
        </div>

        {/* Node Inspector Drawer */}
        <div className="lg:col-span-4 rounded-lg border border-border-subtle bg-surface-1 flex flex-col max-h-[68vh] overflow-hidden">
          <div className="border-b border-border-subtle px-4 py-3 text-xs font-semibold flex items-center justify-between">
            <span>Node Inspector</span>
            {nodeDetail && (
              <span className="font-mono text-[10px] text-accent-violet">
                {nodeDetail.node.node_type}
              </span>
            )}
          </div>

          <div className="flex-1 overflow-y-auto p-4 text-xs space-y-4">
            {!selectedNodeId ? (
              <div className="text-ink-muted py-6 text-center">
                Click any node in the graph to inspect its file location, AST symbols, annotations, and connected dependencies.
              </div>
            ) : loadingDetail ? (
              <div className="text-ink-secondary">Loading node details...</div>
            ) : nodeDetail ? (
              <>
                <div className="space-y-1.5">
                  <div className="font-mono text-sm font-semibold">{nodeDetail.node.label}</div>
                  <div className="font-mono text-[11px] text-ink-secondary break-all">
                    {nodeDetail.node.file_path}
                  </div>
                  <div className="text-[11px] text-ink-muted">
                    {nodeDetail.node.language} · {nodeDetail.node.line_count} lines
                  </div>
                  {nodeDetail.node.annotations.length > 0 && (
                    <div className="flex flex-wrap gap-1 pt-1">
                      {nodeDetail.node.annotations.map((ann) => (
                        <span
                          key={ann}
                          className="rounded bg-surface-2 px-1.5 py-0.5 text-[10px] font-mono text-accent-cyan"
                        >
                          {ann}
                        </span>
                      ))}
                    </div>
                  )}
                </div>

                <div className="flex flex-wrap gap-2">
                  <Link
                    to={`/explorer?repo=${encodeURIComponent(
                      selectedRepoId
                    )}&file=${encodeURIComponent(nodeDetail.node.file_path)}&line=${
                      nodeDetail.node.start_line
                    }`}
                    className="inline-flex items-center gap-1.5 rounded-md bg-accent-violet px-3 py-1.5 text-xs font-medium text-white hover:bg-accent-violet/90"
                  >
                    Open Source
                    <ExternalLink className="h-3.5 w-3.5" />
                  </Link>
                  <Link
                    to={`/impact?repo=${encodeURIComponent(
                      selectedRepoId
                    )}&node=${encodeURIComponent(nodeDetail.node.id)}`}
                    className="inline-flex items-center gap-1.5 rounded-md border border-accent-cyan/40 bg-accent-cyan/10 px-3 py-1.5 text-xs font-medium text-accent-cyan hover:bg-accent-cyan/20"
                  >
                    <Zap className="h-3.5 w-3.5" />
                    Impact Analysis
                  </Link>
                </div>

                <div>
                  <div className="text-[11px] font-semibold uppercase tracking-wider text-ink-muted mb-1.5">
                    Incoming Dependents ({nodeDetail.incoming_edges.length})
                  </div>
                  {nodeDetail.incoming_edges.length === 0 ? (
                    <div className="text-ink-muted">No indexed dependents point to this component.</div>
                  ) : (
                    <div className="space-y-1">
                      {nodeDetail.incoming_edges.map(({ edge, peer }) => (
                        <button
                          key={edge.id}
                          type="button"
                          onClick={() => setSelectedNodeId(peer.id)}
                          className="w-full flex items-center justify-between rounded border border-border-subtle bg-surface-0 px-2.5 py-1.5 hover:border-accent-cyan/50 cursor-pointer text-left"
                        >
                          <span className="font-mono truncate">{peer.label}</span>
                          <span className="text-[10px] font-mono text-ink-muted ml-2 shrink-0">
                            {edge.dependency_type} · L{edge.evidence_lines.join(",")}
                          </span>
                        </button>
                      ))}
                    </div>
                  )}
                </div>

                <div>
                  <div className="text-[11px] font-semibold uppercase tracking-wider text-ink-muted mb-1.5">
                    Outgoing Dependencies ({nodeDetail.outgoing_edges.length})
                  </div>
                  {nodeDetail.outgoing_edges.length === 0 ? (
                    <div className="text-ink-muted">No internal outgoing dependencies recorded.</div>
                  ) : (
                    <div className="space-y-1">
                      {nodeDetail.outgoing_edges.map(({ edge, peer }) => (
                        <button
                          key={edge.id}
                          type="button"
                          onClick={() => setSelectedNodeId(peer.id)}
                          className="w-full flex items-center justify-between rounded border border-border-subtle bg-surface-0 px-2.5 py-1.5 hover:border-accent-violet/50 cursor-pointer text-left"
                        >
                          <span className="font-mono truncate">{peer.label}</span>
                          <span className="text-[10px] font-mono text-ink-muted ml-2 shrink-0">
                            {edge.dependency_type} · L{edge.evidence_lines.join(",")}
                          </span>
                        </button>
                      ))}
                    </div>
                  )}
                </div>

                <div>
                  <div className="text-[11px] font-semibold uppercase tracking-wider text-ink-muted mb-1.5">
                    AST Symbols ({nodeDetail.symbols.length})
                  </div>
                  <div className="space-y-1">
                    {nodeDetail.symbols.map((sym) => (
                      <Link
                        key={sym.id}
                        to={`/explorer?repo=${encodeURIComponent(
                          selectedRepoId
                        )}&file=${encodeURIComponent(nodeDetail.node.file_path)}&line=${
                          sym.start_line
                        }`}
                        className="flex items-center justify-between rounded border border-border-subtle bg-surface-0 px-2.5 py-1.5 hover:border-accent-violet/50"
                      >
                        <span className="font-mono truncate">{sym.name}</span>
                        <span className="text-[10px] font-mono text-ink-muted shrink-0">
                          {sym.symbol_type} · L{sym.start_line}
                        </span>
                      </Link>
                    ))}
                  </div>
                </div>
              </>
            ) : null}
          </div>
        </div>
      </div>
    </div>
  );
}
