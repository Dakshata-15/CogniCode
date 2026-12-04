import { FormEvent, useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import {
  ArrowRight,
  Code2,
  Cpu,
  FileCode2,
  GitFork,
  Info,
  Search,
  Sparkles,
} from "lucide-react";
import { apiClient } from "../services/api";
import type {
  ExplorerSearchHit,
  FileContentResponse,
  Repository,
  RepositoryTreeResponse,
  RetrievalSearchResponse,
  SearchEngineMode,
  TreeNode,
} from "../types/api";
import { FileTree } from "../components/FileTree";
import { CodeViewer } from "../components/CodeViewer";

type ExplorerSearchMode = SearchEngineMode | "filter";

function findFirstFile(nodes: TreeNode[]): string | null {
  for (const node of nodes) {
    if (node.node_type === "file") return node.path;
    const nested = findFirstFile(node.children);
    if (nested) return nested;
  }
  return null;
}

export function ExplorerPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const [repos, setRepos] = useState<Repository[]>([]);
  const [selectedRepoId, setSelectedRepoId] = useState<string>(searchParams.get("repo") ?? "");
  const [treeData, setTreeData] = useState<RepositoryTreeResponse | null>(null);
  const [selectedPath, setSelectedPath] = useState<string | null>(searchParams.get("file"));
  const [highlightLine, setHighlightLine] = useState<number | null>(() => {
    const raw = searchParams.get("line");
    return raw ? Number(raw) : null;
  });
  const [fileData, setFileData] = useState<FileContentResponse | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [searchMode, setSearchMode] = useState<ExplorerSearchMode>("hybrid");
  const [searchHits, setSearchHits] = useState<ExplorerSearchHit[] | null>(null);
  const [retrievalResp, setRetrievalResp] = useState<RetrievalSearchResponse | null>(null);
  const [searching, setSearching] = useState(false);
  const [embeddingMsg, setEmbeddingMsg] = useState<string | null>(null);
  const [embeddingBusy, setEmbeddingBusy] = useState(false);
  const [loadingTree, setLoadingTree] = useState(false);
  const [loadingFile, setLoadingFile] = useState(false);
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
          const firstReady = res.items.find(
            (r) =>
              r.active_version_id !== null ||
              r.latest_version?.status === "COMPLETED" ||
              r.latest_version?.status === "READY"
          );
          if (firstReady) setSelectedRepoId(firstReady.id);
        }
      })
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load repositories."));
  }, []);

  useEffect(() => {
    if (!selectedRepoId) {
      setTreeData(null);
      setFileData(null);
      return;
    }
    let active = true;
    setLoadingTree(true);
    setError(null);
    setSearchHits(null);
    setRetrievalResp(null);
    setEmbeddingMsg(null);

    apiClient
      .getRepositoryTree(selectedRepoId)
      .then((tree) => {
        if (!active) return;
        setTreeData(tree);
        const paramFile = searchParams.get("file");
        const initialFile = paramFile || findFirstFile(tree.tree);
        if (initialFile) {
          setSelectedPath(initialFile);
        } else {
          setSelectedPath(null);
          setFileData(null);
        }
      })
      .catch((err) => {
        if (!active) return;
        setTreeData(null);
        setError(err instanceof Error ? err.message : "Failed to load repository tree.");
      })
      .finally(() => {
        if (active) setLoadingTree(false);
      });

    return () => {
      active = false;
    };
  }, [selectedRepoId]);

  useEffect(() => {
    if (!selectedRepoId || !selectedPath) return;
    let active = true;
    setLoadingFile(true);
    apiClient
      .getRepositoryFile(selectedRepoId, selectedPath)
      .then((res) => {
        if (!active) return;
        setFileData(res);
      })
      .catch((err) => {
        if (!active) return;
        setError(err instanceof Error ? err.message : "Failed to load file contents.");
      })
      .finally(() => {
        if (active) setLoadingFile(false);
      });
    return () => {
      active = false;
    };
  }, [selectedRepoId, selectedPath]);

  function openFile(filePath: string, line?: number | null) {
    setSelectedPath(filePath);
    setHighlightLine(line ?? null);
    const next = new URLSearchParams();
    next.set("repo", selectedRepoId);
    next.set("file", filePath);
    if (line) next.set("line", String(line));
    setSearchParams(next, { replace: true });
  }

  async function handleSearch(event: FormEvent) {
    event.preventDefault();
    const q = searchQuery.trim();
    if (!selectedRepoId || !q) {
      setSearchHits(null);
      setRetrievalResp(null);
      return;
    }
    setError(null);
    setSearching(true);
    try {
      if (searchMode === "filter") {
        setRetrievalResp(null);
        const res = await apiClient.searchExplorer(selectedRepoId, q);
        setSearchHits(res.hits);
      } else {
        setSearchHits(null);
        const res = await apiClient.searchCode(selectedRepoId, searchMode, q, 10);
        setRetrievalResp(res);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Search failed.");
    } finally {
      setSearching(false);
    }
  }

  async function handleGenerateEmbeddings() {
    if (!selectedRepoId) return;
    setError(null);
    setEmbeddingMsg(null);
    setEmbeddingBusy(true);
    try {
      const res = await apiClient.generateEmbeddings(selectedRepoId);
      setEmbeddingMsg(
        `Embeddings ready (${res.model_name}): ${res.newly_embedded} generated, ${res.reused_from_cache} reused across ${res.total_chunks} chunks.`
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to generate embeddings.");
    } finally {
      setEmbeddingBusy(false);
    }
  }

  if (repos.length > 0 && completedRepos.length === 0) {
    return (
      <div className="rounded-lg border border-border-subtle bg-surface-1 p-8 text-center space-y-3">
        <Code2 className="h-8 w-8 mx-auto text-ink-muted" />
        <div className="text-sm font-semibold">No Indexed Snapshots Ready Yet</div>
        <p className="text-xs text-ink-secondary">
          Wait for repository ingestion to finish or inspect progress on the Repositories page.
        </p>
        <Link
          to="/repositories"
          className="inline-flex items-center gap-1.5 rounded-md bg-accent-violet px-3 py-1.5 text-xs font-medium text-white"
        >
          View Repositories
          <ArrowRight className="h-3.5 w-3.5" />
        </Link>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Repository Explorer</h1>
          <p className="text-xs text-ink-secondary mt-0.5">
            Search using natural-language questions or code identifiers (Hybrid RRF, BM25, Vector) and inspect AST symbols.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            value={selectedRepoId}
            onChange={(e) => {
              setSelectedRepoId(e.target.value);
              setSelectedPath(null);
              setHighlightLine(null);
            }}
            className="rounded-md border border-border-subtle bg-surface-1 px-3 py-1.5 text-xs font-mono focus:border-accent-violet focus:outline-none"
          >
            <option value="">Select repository...</option>
            {completedRepos.map((repo) => (
              <option key={repo.id} value={repo.id}>
                {repo.owner}/{repo.name}
              </option>
            ))}
          </select>

          {selectedRepoId && (
            <button
              type="button"
              onClick={handleGenerateEmbeddings}
              disabled={embeddingBusy}
              className="inline-flex items-center gap-1.5 rounded-md border border-border-subtle bg-surface-1 px-2.5 py-1.5 text-xs font-medium text-ink-secondary hover:text-ink-primary disabled:opacity-50 cursor-pointer"
            >
              <Cpu className="h-3.5 w-3.5 text-accent-violet" />
              {embeddingBusy ? "Embedding..." : "Generate Embeddings"}
            </button>
          )}
        </div>
      </div>

      {/* Hybrid / BM25 / Vector Search Bar */}
      <form
        onSubmit={handleSearch}
        className="rounded-lg border border-border-subtle bg-surface-1 p-3 flex flex-wrap items-center gap-2"
      >
        <div className="relative flex-1 min-w-[240px] flex items-center">
          <Search className="h-3.5 w-3.5 text-ink-muted absolute left-3 pointer-events-none" />
          <input
            type="text"
            value={searchQuery}
            onChange={(e) => {
              setSearchQuery(e.target.value);
              if (!e.target.value.trim()) {
                setSearchHits(null);
                setRetrievalResp(null);
              }
            }}
            placeholder="Ask or search code (e.g. 'Where are pet types validated?' or 'processCreationForm')..."
            className="w-full rounded-md border border-border-subtle bg-surface-0 pl-8 pr-3 py-1.5 text-xs focus:border-accent-violet focus:outline-none"
          />
        </div>

        <div className="flex items-center rounded-md border border-border-subtle bg-surface-0 p-0.5 text-[11px]">
          {(
            [
              { id: "hybrid", label: "Hybrid RRF" },
              { id: "bm25", label: "BM25" },
              { id: "vector", label: "Vector" },
              { id: "filter", label: "File/Symbol" },
            ] as const
          ).map((tab) => (
            <button
              key={tab.id}
              type="button"
              onClick={() => setSearchMode(tab.id)}
              className={`rounded px-2.5 py-1 font-medium transition-colors cursor-pointer ${
                searchMode === tab.id
                  ? "bg-accent-violet text-white"
                  : "text-ink-secondary hover:text-ink-primary"
              }`}
            >
              {tab.label}
            </button>
          ))}
        </div>

        <button
          type="submit"
          disabled={searching || !selectedRepoId}
          className="rounded-md bg-accent-violet px-3.5 py-1.5 text-xs font-medium text-white hover:bg-accent-violet/90 disabled:opacity-50 cursor-pointer"
        >
          {searching ? "Searching..." : "Search"}
        </button>
      </form>

      {embeddingMsg && (
        <div className="rounded-md border border-emerald-500/30 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-300">
          {embeddingMsg}
        </div>
      )}

      {error && (
        <div className="rounded-md border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-300">
          {error}
        </div>
      )}

      {/* Hybrid / BM25 / Vector Ranked Results */}
      {retrievalResp !== null && (
        <div className="rounded-lg border border-border-subtle bg-surface-1 p-3 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <div className="flex items-center gap-2">
              <span className="font-semibold">
                Retrieval Results ({retrievalResp.total})
              </span>
              <span className="rounded bg-accent-violet/15 px-2 py-0.5 text-[10px] font-mono text-accent-violet">
                {retrievalResp.mode}
              </span>
              <span className="text-ink-muted font-mono">{retrievalResp.latency_ms} ms</span>
            </div>
            <button
              type="button"
              onClick={() => setRetrievalResp(null)}
              className="text-accent-cyan hover:underline cursor-pointer"
            >
              Close results
            </button>
          </div>

          {retrievalResp.degraded_reason && (
            <div className="flex items-start gap-2 rounded border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-[11px] text-amber-300">
              <Info className="h-3.5 w-3.5 shrink-0 mt-0.5" />
              <span>
                Vector search unavailable ({retrievalResp.degraded_reason}). Showing exact BM25 keyword results.
              </span>
            </div>
          )}

          {retrievalResp.results.length === 0 ? (
            <div className="text-xs text-ink-secondary py-2">
              No matching code chunks found in this snapshot.
            </div>
          ) : (
            <div className="grid grid-cols-1 gap-2 max-h-72 overflow-y-auto">
              {retrievalResp.results.map((hit, idx) => (
                <button
                  key={hit.chunk_id}
                  type="button"
                  onClick={() => openFile(hit.file_path, hit.start_line)}
                  className="text-left rounded-md border border-border-subtle bg-surface-0 p-3 hover:border-accent-violet/60 transition-colors cursor-pointer space-y-1.5"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                    <div className="flex items-center gap-2 min-w-0">
                      <span className="font-mono text-ink-muted">#{idx + 1}</span>
                      <span className="font-mono font-medium text-accent-cyan truncate">
                        {hit.file_path}
                      </span>
                      <span className="rounded bg-surface-2 px-1.5 py-0.5 text-[10px] font-mono text-ink-secondary">
                        L{hit.start_line}–L{hit.end_line}
                      </span>
                      {hit.symbol_name && (
                        <span className="rounded bg-accent-violet/15 px-1.5 py-0.5 text-[10px] font-mono text-accent-violet">
                          {hit.symbol_name}
                        </span>
                      )}
                    </div>
                    <div className="flex items-center gap-1.5 text-[10px] font-mono text-ink-muted">
                      <span>score: {hit.score.toFixed(4)}</span>
                      {hit.bm25_rank !== null && <span>· BM25 #{hit.bm25_rank}</span>}
                      {hit.vector_rank !== null && <span>· Vec #{hit.vector_rank}</span>}
                    </div>
                  </div>
                  <pre className="text-[11px] font-mono text-ink-secondary overflow-hidden whitespace-pre-wrap line-clamp-3 bg-surface-1 rounded p-2 border border-border-subtle/60">
                    {hit.content}
                  </pre>
                </button>
              ))}
            </div>
          )}
        </div>
      )}

      {searchHits !== null && (
        <div className="rounded-lg border border-border-subtle bg-surface-1 p-3 space-y-2">
          <div className="flex items-center justify-between text-xs text-ink-muted">
            <span>File & Symbol Matches ({searchHits.length})</span>
            <button
              type="button"
              onClick={() => setSearchHits(null)}
              className="text-accent-cyan hover:underline cursor-pointer"
            >
              Clear
            </button>
          </div>
          {searchHits.length === 0 ? (
            <div className="text-xs text-ink-secondary">No matching files or symbols found.</div>
          ) : (
            <div className="grid grid-cols-1 gap-1 max-h-48 overflow-y-auto">
              {searchHits.map((hit, idx) => (
                <button
                  key={`${hit.file_path}-${hit.symbol_name ?? "file"}-${idx}`}
                  type="button"
                  onClick={() => {
                    openFile(hit.file_path, hit.start_line);
                    setSearchHits(null);
                  }}
                  className="flex items-center justify-between rounded px-2.5 py-1.5 text-left text-xs hover:bg-surface-2 cursor-pointer"
                >
                  <span className="font-mono truncate">
                    {hit.hit_type === "symbol" ? (
                      <>
                        <span className="text-accent-violet">{hit.symbol_name}</span>
                        <span className="text-ink-muted"> — {hit.file_path}:{hit.start_line}</span>
                      </>
                    ) : (
                      hit.file_path
                    )}
                  </span>
                  <span className="rounded bg-surface-2 px-1.5 py-0.5 text-[10px] font-mono text-ink-muted ml-2">
                    {hit.symbol_type ?? hit.language}
                  </span>
                </button>
              ))}
            </div>
          )}
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        {/* File Tree */}
        <div className="lg:col-span-3 rounded-lg border border-border-subtle bg-surface-1 flex flex-col max-h-[70vh]">
          <div className="border-b border-border-subtle px-3 py-2.5 flex items-center justify-between text-xs">
            <span className="font-semibold">Files</span>
            {treeData && (
              <span className="text-ink-muted font-mono">
                {treeData.total_files} · {treeData.commit_sha.slice(0, 7)}
              </span>
            )}
          </div>
          <div className="flex-1 overflow-y-auto p-2">
            {loadingTree ? (
              <div className="p-4 text-xs text-ink-secondary">Loading file tree...</div>
            ) : treeData ? (
              <FileTree
                nodes={treeData.tree}
                selectedPath={selectedPath}
                onSelectFile={(p) => openFile(p, null)}
              />
            ) : (
              <div className="p-4 text-xs text-ink-muted">Select an indexed repository.</div>
            )}
          </div>
        </div>

        {/* Source Code Viewer */}
        <div className="lg:col-span-6 rounded-lg border border-border-subtle bg-surface-1 flex flex-col max-h-[70vh] overflow-hidden">
          <div className="border-b border-border-subtle px-4 py-2.5 flex items-center justify-between gap-2 text-xs">
            <div className="flex items-center gap-2 min-w-0">
              <FileCode2 className="h-3.5 w-3.5 text-accent-cyan shrink-0" />
              <span className="font-mono truncate">{fileData?.file_path ?? "No file selected"}</span>
            </div>
            {fileData && (
              <span className="shrink-0 font-mono text-ink-muted">
                {fileData.language} · {fileData.line_count} lines
              </span>
            )}
          </div>
          <div className="flex-1 overflow-auto bg-surface-0">
            {loadingFile ? (
              <div className="p-6 text-xs text-ink-secondary">Loading file source...</div>
            ) : fileData ? (
              <CodeViewer
                code={fileData.content}
                language={fileData.language}
                filePath={fileData.file_path}
                highlightLine={highlightLine}
              />
            ) : (
              <div className="p-8 text-center text-xs text-ink-muted">
                Select a file from the tree to inspect syntax-highlighted code.
              </div>
            )}
          </div>
        </div>

        {/* AST Symbols & Dependencies */}
        <div className="lg:col-span-3 rounded-lg border border-border-subtle bg-surface-1 flex flex-col max-h-[70vh] overflow-hidden">
          <div className="border-b border-border-subtle px-3 py-2.5 flex items-center gap-1.5 text-xs font-semibold">
            <Sparkles className="h-3.5 w-3.5 text-accent-violet" />
            AST Symbols & Dependencies
          </div>
          <div className="flex-1 overflow-y-auto p-3 space-y-4 text-xs">
            <div>
              <div className="text-[11px] font-semibold uppercase tracking-wider text-ink-muted mb-2">
                Symbols ({fileData?.symbols.length ?? 0})
              </div>
              {!fileData || fileData.symbols.length === 0 ? (
                <div className="text-ink-muted">No AST symbols extracted for this file.</div>
              ) : (
                <div className="space-y-1.5">
                  {fileData.symbols.map((sym) => (
                    <button
                      key={sym.id}
                      type="button"
                      onClick={() => setHighlightLine(sym.start_line)}
                      className="w-full text-left rounded border border-border-subtle bg-surface-0 px-2.5 py-2 hover:border-accent-violet/50 transition-colors cursor-pointer"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono font-medium truncate">{sym.name}</span>
                        <span className="rounded bg-accent-violet/15 px-1.5 py-0.5 text-[10px] font-mono text-accent-violet">
                          {sym.symbol_type}
                        </span>
                      </div>
                      <div className="text-[11px] text-ink-muted font-mono mt-0.5">
                        L{sym.start_line}–L{sym.end_line}
                      </div>
                      {sym.annotations.length > 0 && (
                        <div className="flex flex-wrap gap-1 mt-1">
                          {sym.annotations.map((ann) => (
                            <span
                              key={ann}
                              className="rounded bg-surface-2 px-1 py-0.5 text-[10px] font-mono text-accent-cyan"
                            >
                              {ann}
                            </span>
                          ))}
                        </div>
                      )}
                    </button>
                  ))}
                </div>
              )}
            </div>

            <div>
              <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-ink-muted mb-2">
                <GitFork className="h-3 w-3" />
                Dependencies ({fileData?.dependencies.length ?? 0})
              </div>
              {!fileData || fileData.dependencies.length === 0 ? (
                <div className="text-ink-muted">No imports or injections recorded.</div>
              ) : (
                <div className="space-y-1.5">
                  {fileData.dependencies.map((dep, i) => (
                    <div
                      key={`${dep.target_name}-${dep.evidence_line}-${i}`}
                      className="rounded border border-border-subtle bg-surface-0 px-2.5 py-2 space-y-1"
                    >
                      <div className="flex items-center justify-between gap-1">
                        <span className="font-mono text-ink-primary truncate">{dep.target_name}</span>
                        <span className="rounded bg-surface-2 px-1.5 py-0.5 text-[10px] font-mono text-ink-muted">
                          {dep.dependency_type}
                        </span>
                      </div>
                      <div className="flex items-center justify-between text-[11px] text-ink-muted">
                        <span>L{dep.evidence_line}</span>
                        {dep.target_file_path && (
                          <button
                            type="button"
                            onClick={() => openFile(dep.target_file_path!, 1)}
                            className="text-accent-cyan hover:underline cursor-pointer truncate max-w-[140px]"
                          >
                            Open target
                          </button>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
