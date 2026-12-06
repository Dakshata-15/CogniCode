import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import {
  AlertTriangle,
  ArrowRight,
  ExternalLink,
  GitBranch,
  Info,
  ShieldAlert,
  TestTube2,
  Zap,
} from "lucide-react";
import { apiClient } from "../services/api";
import type {
  ComponentOption,
  ImpactPathStep,
  ImpactReportResponse,
  ImpactedComponent,
  Repository,
  RepositoryVersion,
} from "../types/api";

function ImpactComponentCard({
  item,
  repoId,
  targetNodeId,
  versionId,
}: {
  item: ImpactedComponent;
  repoId: string;
  targetNodeId: string;
  versionId: string;
}) {
  const [paths, setPaths] = useState<ImpactPathStep[][] | null>(null);
  const [loadingPaths, setLoadingPaths] = useState(false);

  async function handleLoadPaths() {
    if (paths !== null) {
      setPaths(null);
      return;
    }
    setLoadingPaths(true);
    try {
      const res = await apiClient.getImpactPaths(repoId, targetNodeId, item.node.id, versionId);
      setPaths(res.paths);
    } finally {
      setLoadingPaths(false);
    }
  }

  const lineRef = item.evidence_lines[0] ?? item.node.start_line;
  const explorerUrl = `/explorer?repo=${encodeURIComponent(repoId)}&file=${encodeURIComponent(
    item.node.file_path
  )}&line=${lineRef}`;

  return (
    <div className="rounded-md border border-border-subtle bg-surface-0 p-3 space-y-2 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <span className="font-mono font-semibold text-ink-primary">{item.node.label}</span>
          <span className="rounded bg-surface-2 px-1.5 py-0.5 text-[10px] font-mono text-ink-muted">
            {item.node.node_type}
          </span>
          <span
            className={`rounded px-1.5 py-0.5 text-[10px] font-mono ${
              item.confidence === "VERIFIED_STATIC"
                ? "bg-emerald-500/15 text-emerald-400"
                : "bg-amber-500/15 text-amber-300"
            }`}
          >
            {item.confidence} · depth {item.depth}
          </span>
        </div>

        <div className="flex items-center gap-3 shrink-0">
          {item.depth >= 1 && item.confidence === "VERIFIED_STATIC" && (
            <button
              type="button"
              onClick={handleLoadPaths}
              className="inline-flex items-center gap-1 text-[11px] text-accent-violet hover:underline cursor-pointer"
            >
              <GitBranch className="h-3 w-3" />
              {loadingPaths ? "Loading..." : paths ? "Hide paths" : "Inspect paths"}
            </button>
          )}
          <Link
            to={explorerUrl}
            className="inline-flex items-center gap-1 text-[11px] text-accent-cyan hover:underline"
          >
            Open source
            <ExternalLink className="h-3 w-3" />
          </Link>
        </div>
      </div>

      <div className="font-mono text-[11px] text-ink-muted truncate">{item.node.file_path}</div>
      <div className="text-ink-secondary">{item.reason}</div>

      {item.dependency_path.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5 pt-1 text-[11px] font-mono text-ink-muted">
          {item.dependency_path.map((step, i) => (
            <span key={`${step.from_node_id}-${step.to_node_id}-${i}`} className="inline-flex items-center gap-1">
              <span className="text-ink-secondary">{step.from_label}</span>
              <span className="text-accent-violet">[{step.dependency_type}]</span>
              <ArrowRight className="h-3 w-3" />
              {i === item.dependency_path.length - 1 && (
                <span className="text-accent-cyan">{step.to_label}</span>
              )}
            </span>
          ))}
        </div>
      )}

      {paths && (
        <div className="mt-2 rounded border border-border-subtle bg-surface-1 p-2.5 space-y-1.5">
          <div className="text-[10px] font-semibold uppercase tracking-wider text-ink-muted">
            Detailed Dependency Paths ({paths.length})
          </div>
          {paths.map((p, idx) => (
            <div key={idx} className="text-[11px] font-mono text-ink-secondary space-y-0.5">
              {p.map((step, sIdx) => (
                <div key={sIdx}>
                  {sIdx + 1}. {step.explanation}
                </div>
              ))}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export function ImpactAnalysisPage() {
  const [searchParams] = useSearchParams();
  const [repos, setRepos] = useState<Repository[]>([]);
  const [versions, setVersions] = useState<RepositoryVersion[]>([]);
  const [components, setComponents] = useState<ComponentOption[]>([]);

  const [selectedRepoId, setSelectedRepoId] = useState(searchParams.get("repo") ?? "");
  const [selectedVersionId, setSelectedVersionId] = useState("");
  const [selectedNodeId, setSelectedNodeId] = useState(searchParams.get("node") ?? "");
  const [selectedSymbolId, setSelectedSymbolId] = useState("");
  const [maxDepth, setMaxDepth] = useState(4);
  const [componentSearch, setComponentSearch] = useState("");

  const [report, setReport] = useState<ImpactReportResponse | null>(null);
  const [analyzing, setAnalyzing] = useState(false);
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

  const filteredComponents = useMemo(() => {
    const q = componentSearch.trim().toLowerCase();
    if (!q) return components;
    return components.filter(
      (c) => c.label.toLowerCase().includes(q) || c.file_path.toLowerCase().includes(q)
    );
  }, [components, componentSearch]);

  const selectedComponent = useMemo(
    () => components.find((c) => c.node_id === selectedNodeId) ?? null,
    [components, selectedNodeId]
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
      setComponents([]);
      return;
    }
    apiClient
      .listRepositoryComponents(selectedRepoId, selectedVersionId || undefined)
      .then((res) => {
        setComponents(res.components);
        if (!selectedNodeId && res.components.length > 0) {
          const preferred =
            res.components.find((c) => c.node_type === "REPOSITORY") ??
            res.components.find((c) => c.node_type === "ENTITY") ??
            res.components[0];
          setSelectedNodeId(preferred.node_id);
        }
      })
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load components."));
  }, [selectedRepoId, selectedVersionId]);

  async function handleAnalyze(overrideNodeId?: string) {
    const nodeTarget = overrideNodeId ?? selectedNodeId;
    if (!selectedRepoId || (!nodeTarget && !selectedSymbolId)) return;
    setAnalyzing(true);
    setError(null);
    try {
      const res = await apiClient.runImpactAnalysis(selectedRepoId, {
        target_type: selectedSymbolId ? "symbol" : "file",
        node_id: selectedSymbolId ? undefined : nodeTarget,
        symbol_id: selectedSymbolId || undefined,
        version_id: selectedVersionId || undefined,
        max_depth: maxDepth,
      });
      setReport(res);
    } catch (err) {
      setReport(null);
      setError(err instanceof Error ? err.message : "Impact analysis failed.");
    } finally {
      setAnalyzing(false);
    }
  }

  // Auto-run when navigated via ?repo=...&node=...
  useEffect(() => {
    const paramNode = searchParams.get("node");
    if (selectedRepoId && paramNode && components.some((c) => c.node_id === paramNode)) {
      handleAnalyze(paramNode);
    }
  }, [selectedRepoId, components]);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Change Impact Analysis</h1>
          <p className="text-xs text-ink-secondary mt-0.5">
            Static-analysis estimate of direct dependents, transitive downstream impact, and related tests.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <select
            value={selectedRepoId}
            onChange={(e) => {
              setSelectedRepoId(e.target.value);
              setSelectedNodeId("");
              setSelectedSymbolId("");
              setReport(null);
            }}
            className="rounded-md border border-border-subtle bg-surface-1 px-3 py-1.5 text-xs font-mono"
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
              className="rounded-md border border-border-subtle bg-surface-1 px-2.5 py-1.5 text-xs font-mono"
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

      {/* Target Selection Panel */}
      <div className="rounded-lg border border-border-subtle bg-surface-1 p-4 space-y-3">
        <div className="grid grid-cols-1 gap-3 md:grid-cols-12">
          <div className="md:col-span-3">
            <label className="block text-xs text-ink-secondary mb-1">Filter Files</label>
            <input
              type="text"
              value={componentSearch}
              onChange={(e) => setComponentSearch(e.target.value)}
              placeholder="Search component or path..."
              className="w-full rounded-md border border-border-subtle bg-surface-0 px-3 py-2 text-xs focus:border-accent-violet focus:outline-none"
            />
          </div>

          <div className="md:col-span-4">
            <label className="block text-xs text-ink-secondary mb-1">Target File / Component</label>
            <select
              value={selectedNodeId}
              onChange={(e) => {
                setSelectedNodeId(e.target.value);
                setSelectedSymbolId("");
              }}
              className="w-full rounded-md border border-border-subtle bg-surface-0 px-3 py-2 text-xs font-mono"
            >
              <option value="">Select component...</option>
              {filteredComponents.map((c) => (
                <option key={c.node_id} value={c.node_id}>
                  [{c.node_type}] {c.label} — {c.file_path}
                </option>
              ))}
            </select>
          </div>

          <div className="md:col-span-3">
            <label className="block text-xs text-ink-secondary mb-1">
              Target Symbol (optional)
            </label>
            <select
              value={selectedSymbolId}
              onChange={(e) => setSelectedSymbolId(e.target.value)}
              className="w-full rounded-md border border-border-subtle bg-surface-0 px-3 py-2 text-xs font-mono"
            >
              <option value="">Entire file</option>
              {(selectedComponent?.symbols ?? []).map((s) => (
                <option key={s.id} value={s.id}>
                  {s.symbol_type}: {s.name} (L{s.start_line})
                </option>
              ))}
            </select>
          </div>

          <div className="md:col-span-2 flex items-end gap-2">
            <div className="w-16">
              <label className="block text-xs text-ink-secondary mb-1">Depth</label>
              <select
                value={maxDepth}
                onChange={(e) => setMaxDepth(Number(e.target.value))}
                className="w-full rounded-md border border-border-subtle bg-surface-0 px-2 py-2 text-xs font-mono"
              >
                {[1, 2, 3, 4, 5, 6].map((d) => (
                  <option key={d} value={d}>
                    {d}
                  </option>
                ))}
              </select>
            </div>
            <button
              type="button"
              onClick={() => handleAnalyze()}
              disabled={analyzing || !selectedRepoId || (!selectedNodeId && !selectedSymbolId)}
              className="flex-1 inline-flex items-center justify-center gap-1.5 rounded-md bg-accent-violet px-3 py-2 text-xs font-medium text-white hover:bg-accent-violet/90 disabled:opacity-50 cursor-pointer"
            >
              <Zap className="h-3.5 w-3.5" />
              {analyzing ? "Analyzing..." : "Analyze"}
            </button>
          </div>
        </div>
      </div>

      {error && (
        <div className="flex items-center gap-2 rounded-md border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-300">
          <AlertTriangle className="h-4 w-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {!report && !analyzing && (
        <div className="rounded-lg border border-border-subtle bg-surface-1 p-10 text-center space-y-2">
          <Zap className="h-8 w-8 mx-auto text-accent-violet opacity-80" />
          <div className="text-sm font-medium">Select a Component to Estimate Change Impact</div>
          <p className="text-xs text-ink-muted max-w-lg mx-auto">
            CogniCode traverses indexed imports, inheritance, and dependency-injection edges via BFS to surface direct dependents, transitive downstream components, and related tests.
          </p>
        </div>
      )}

      {report && (
        <div className="space-y-5">
          {/* Summary Stats */}
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
            <div className="rounded-lg border border-border-subtle bg-surface-1 p-3.5">
              <div className="text-[11px] text-ink-muted">Direct Dependents</div>
              <div className="mt-1 text-lg font-semibold text-emerald-400">
                {report.summary.direct_dependents_count}
              </div>
            </div>
            <div className="rounded-lg border border-border-subtle bg-surface-1 p-3.5">
              <div className="text-[11px] text-ink-muted">Downstream Indirect</div>
              <div className="mt-1 text-lg font-semibold text-accent-violet">
                {report.summary.indirect_impacts_count}
              </div>
            </div>
            <div className="rounded-lg border border-border-subtle bg-surface-1 p-3.5">
              <div className="text-[11px] text-ink-muted">Related Tests</div>
              <div className="mt-1 text-lg font-semibold text-accent-cyan">
                {report.summary.related_tests_count}
              </div>
            </div>
            <div className="rounded-lg border border-border-subtle bg-surface-1 p-3.5">
              <div className="text-[11px] text-ink-muted">Outgoing Deps</div>
              <div className="mt-1 text-lg font-semibold">
                {report.summary.outgoing_dependencies_count}
              </div>
            </div>
            <div className="rounded-lg border border-border-subtle bg-surface-1 p-3.5">
              <div className="text-[11px] text-ink-muted">Affected Modules</div>
              <div className="mt-1 text-lg font-semibold">{report.summary.affected_modules_count}</div>
            </div>
            <div className="rounded-lg border border-border-subtle bg-surface-1 p-3.5">
              <div className="text-[11px] text-ink-muted">Cycles Guarded</div>
              <div className="mt-1 text-lg font-semibold">{report.summary.cycles_detected}</div>
            </div>
          </div>

          {/* Limitations Disclaimer */}
          <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-3.5 flex items-start gap-2.5 text-xs text-amber-200">
            <ShieldAlert className="h-4 w-4 shrink-0 mt-0.5 text-amber-300" />
            <div className="space-y-1">
              <div className="font-semibold">Static Analysis Impact Estimate</div>
              <ul className="list-disc list-inside space-y-0.5 opacity-90">
                {report.limitations.map((lim) => (
                  <li key={lim}>{lim}</li>
                ))}
              </ul>
            </div>
          </div>

          {/* Direct Dependents */}
          <div className="rounded-lg border border-border-subtle bg-surface-1 p-4 space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold">
                Direct Dependents ({report.direct_dependents.length})
              </h2>
              <Link
                to={`/explorer?repo=${encodeURIComponent(
                  selectedRepoId
                )}&file=${encodeURIComponent(report.target_node.file_path)}&line=${
                  report.target_symbol?.start_line ?? report.target_node.start_line
                }`}
                className="inline-flex items-center gap-1 text-xs text-accent-cyan hover:underline"
              >
                Inspect target source
                <ExternalLink className="h-3 w-3" />
              </Link>
            </div>
            {report.direct_dependents.length === 0 ? (
              <div className="text-xs text-ink-muted">
                No direct incoming static dependents found for{" "}
                <code className="font-mono">{report.target_node.label}</code> (entry points and controllers typically have zero incoming static dependents).
              </div>
            ) : (
              <div className="space-y-2">
                {report.direct_dependents.map((item) => (
                  <ImpactComponentCard
                    key={item.node.id}
                    item={item}
                    repoId={selectedRepoId}
                    targetNodeId={report.target_node.id}
                    versionId={report.version_id}
                  />
                ))}
              </div>
            )}
          </div>

          {/* Indirect Downstream Impacts */}
          <div className="rounded-lg border border-border-subtle bg-surface-1 p-4 space-y-3">
            <h2 className="text-sm font-semibold">
              Potential Indirect Downstream Impact ({report.indirect_impacts.length})
            </h2>
            {report.indirect_impacts.length === 0 ? (
              <div className="text-xs text-ink-muted">No transitive downstream components detected within depth {maxDepth}.</div>
            ) : (
              <div className="space-y-2">
                {report.indirect_impacts.map((item) => (
                  <ImpactComponentCard
                    key={item.node.id}
                    item={item}
                    repoId={selectedRepoId}
                    targetNodeId={report.target_node.id}
                    versionId={report.version_id}
                  />
                ))}
              </div>
            )}
          </div>

          {/* Related Tests */}
          <div className="rounded-lg border border-border-subtle bg-surface-1 p-4 space-y-3">
            <h2 className="text-sm font-semibold flex items-center gap-2">
              <TestTube2 className="h-4 w-4 text-accent-cyan" />
              Related Tests ({report.related_tests.length})
            </h2>
            {report.related_tests.length === 0 ? (
              <div className="text-xs text-ink-muted">No related test files detected.</div>
            ) : (
              <div className="space-y-2">
                {report.related_tests.map((item) => (
                  <ImpactComponentCard
                    key={item.node.id}
                    item={item}
                    repoId={selectedRepoId}
                    targetNodeId={report.target_node.id}
                    versionId={report.version_id}
                  />
                ))}
              </div>
            )}
          </div>

          {/* Target's Outgoing Dependencies */}
          <div className="rounded-lg border border-border-subtle bg-surface-1 p-4 space-y-3">
            <h2 className="text-sm font-semibold flex items-center gap-2">
              <Info className="h-4 w-4 text-ink-muted" />
              Target&apos;s Outgoing Dependencies ({report.outgoing_dependencies.length})
            </h2>
            {report.outgoing_dependencies.length === 0 ? (
              <div className="text-xs text-ink-muted">No internal outgoing dependencies recorded for this target.</div>
            ) : (
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 text-xs">
                {report.outgoing_dependencies.map(({ edge, peer }) => (
                  <Link
                    key={edge.id}
                    to={`/explorer?repo=${encodeURIComponent(
                      selectedRepoId
                    )}&file=${encodeURIComponent(peer.file_path)}&line=${peer.start_line}`}
                    className="flex items-center justify-between rounded border border-border-subtle bg-surface-0 px-3 py-2 hover:border-accent-violet/50"
                  >
                    <span className="font-mono truncate">{peer.label}</span>
                    <span className="text-[10px] font-mono text-ink-muted ml-2 shrink-0">
                      {edge.dependency_type} · L{edge.evidence_lines.join(",")}
                    </span>
                  </Link>
                ))}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
