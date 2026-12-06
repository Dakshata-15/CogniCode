import { useEffect, useMemo, useState } from "react";
import { AlertTriangle, BarChart3, CheckCircle2, Database, Play, SkipForward, XCircle } from "lucide-react";
import { apiClient } from "../services/api";
import type {
  BenchmarkEvaluationStatus,
  BenchmarkQuestion,
  BenchmarkResult,
  BenchmarkRunSummaryResponse,
  ModeEvaluationReport,
  Repository,
  RetrievalMode,
} from "../types/api";

const ALL_MODES: { id: RetrievalMode; label: string }[] = [
  { id: "BM25", label: "BM25 Keyword" },
  { id: "VECTOR", label: "Vector (pgvector)" },
  { id: "HYBRID_RRF", label: "Hybrid RRF" },
];

function getModeBadgeStyle(status: BenchmarkEvaluationStatus): string {
  switch (status) {
    case "COMPLETED":
      return "border-emerald-500/30 bg-emerald-500/10 text-emerald-300";
    case "SKIPPED_QUOTA":
    case "DEGRADED":
    case "SKIPPED":
      return "border-amber-500/30 bg-amber-500/10 text-amber-300";
    case "FAILED":
      return "border-rose-500/30 bg-rose-500/10 text-rose-300";
  }
}

export function BenchmarksPage() {
  const [repos, setRepos] = useState<Repository[]>([]);
  const [questions, setQuestions] = useState<BenchmarkQuestion[]>([]);
  const [results, setResults] = useState<BenchmarkResult[]>([]);
  const [selectedRepoId, setSelectedRepoId] = useState("");
  const [runName, setRunName] = useState("phase3-eval");
  const [selectedModes, setSelectedModes] = useState<RetrievalMode[]>([
    "BM25",
    "VECTOR",
    "HYBRID_RRF",
  ]);
  const [lastRun, setLastRun] = useState<BenchmarkRunSummaryResponse | null>(null);
  const [expandedResultId, setExpandedResultId] = useState<string | null>(null);
  const [running, setRunning] = useState(false);
  const [seeding, setSeeding] = useState(false);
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

  async function loadAll() {
    setError(null);
    try {
      const [repoList, qList, resList] = await Promise.all([
        apiClient.listRepositories(),
        apiClient.listBenchmarkQuestions(),
        apiClient.listBenchmarkResults(),
      ]);
      setRepos(repoList.items);
      setQuestions(qList);
      setResults(resList);
      if (!selectedRepoId) {
        const ready = repoList.items.find(
          (r) =>
            r.active_version_id !== null ||
            r.latest_version?.status === "COMPLETED" ||
            r.latest_version?.status === "READY"
        );
        if (ready) setSelectedRepoId(ready.id);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load benchmark data.");
    }
  }

  useEffect(() => {
    loadAll();
  }, []);

  function toggleMode(mode: RetrievalMode) {
    setSelectedModes((prev) =>
      prev.includes(mode) ? prev.filter((m) => m !== mode) : [...prev, mode]
    );
  }

  async function handleSeed() {
    setSeeding(true);
    setError(null);
    try {
      await apiClient.seedBenchmarkQuestions();
      const qList = await apiClient.listBenchmarkQuestions();
      setQuestions(qList);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to seed questions.");
    } finally {
      setSeeding(false);
    }
  }

  async function handleRun() {
    if (!selectedRepoId || selectedModes.length === 0) return;
    setRunning(true);
    setError(null);
    try {
      const summary = await apiClient.runBenchmark(selectedRepoId, runName.trim() || "eval", selectedModes);
      setLastRun(summary);
      const updated = await apiClient.listBenchmarkResults();
      setResults(updated);
      if (summary.results.length > 0) {
        setExpandedResultId(summary.results[0].id);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Benchmark run failed.");
    } finally {
      setRunning(false);
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Benchmark & Evaluation</h1>
          <p className="text-sm text-ink-secondary mt-1">
            Measure Recall@5, Mean Reciprocal Rank (MRR), and retrieval latency across BM25, Vector, and Hybrid RRF.
          </p>
        </div>
        <button
          type="button"
          onClick={handleSeed}
          disabled={seeding}
          className="inline-flex items-center gap-1.5 rounded-md border border-border-subtle bg-surface-1 px-3 py-1.5 text-xs font-medium text-ink-secondary hover:text-ink-primary cursor-pointer"
        >
          <Database className="h-3.5 w-3.5 text-accent-cyan" />
          {seeding ? "Seeding..." : `Seed Dataset (${questions.length} loaded)`}
        </button>
      </div>

      {error && (
        <div className="rounded-md border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-300">
          {error}
        </div>
      )}

      {/* Runner Configuration */}
      <div className="rounded-lg border border-border-subtle bg-surface-1 p-5 space-y-4">
        <div className="text-sm font-semibold flex items-center gap-2">
          <BarChart3 className="h-4 w-4 text-accent-violet" />
          Run Retrieval Evaluation
        </div>
        <div className="grid grid-cols-1 gap-4 md:grid-cols-12">
          <div className="md:col-span-5">
            <label className="block text-xs text-ink-secondary mb-1.5">Target Repository</label>
            <select
              value={selectedRepoId}
              onChange={(e) => setSelectedRepoId(e.target.value)}
              className="w-full rounded-md border border-border-subtle bg-surface-0 px-3 py-2 text-xs font-mono focus:border-accent-violet focus:outline-none"
            >
              <option value="">Select indexed repository...</option>
              {completedRepos.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.owner}/{r.name}
                </option>
              ))}
            </select>
          </div>
          <div className="md:col-span-3">
            <label className="block text-xs text-ink-secondary mb-1.5">Run Label</label>
            <input
              type="text"
              value={runName}
              onChange={(e) => setRunName(e.target.value)}
              className="w-full rounded-md border border-border-subtle bg-surface-0 px-3 py-2 text-xs font-mono focus:border-accent-violet focus:outline-none"
            />
          </div>
          <div className="md:col-span-4 flex items-end justify-between gap-3">
            <div className="flex flex-wrap gap-1.5">
              {ALL_MODES.map((m) => {
                const active = selectedModes.includes(m.id);
                return (
                  <button
                    key={m.id}
                    type="button"
                    onClick={() => toggleMode(m.id)}
                    className={`rounded border px-2 py-1 text-[11px] font-medium cursor-pointer ${
                      active
                        ? "border-accent-violet bg-accent-violet/15 text-accent-violet"
                        : "border-border-subtle bg-surface-0 text-ink-muted"
                    }`}
                  >
                    {m.label}
                  </button>
                );
              })}
            </div>
            <button
              type="button"
              onClick={handleRun}
              disabled={running || !selectedRepoId || selectedModes.length === 0}
              className="inline-flex items-center gap-1.5 rounded-md bg-accent-violet px-4 py-2 text-xs font-medium text-white hover:bg-accent-violet/90 disabled:opacity-50 cursor-pointer shrink-0"
            >
              <Play className="h-3.5 w-3.5" />
              {running ? "Running..." : "Run"}
            </button>
          </div>
        </div>

        {lastRun && (
          <div className="space-y-2 pt-1">
            {(lastRun.mode_reports && lastRun.mode_reports.length > 0
              ? lastRun.mode_reports
              : [
                  ...lastRun.results.map(
                    (r): ModeEvaluationReport => ({
                      mode: r.retrieval_mode,
                      status: "COMPLETED",
                      reason: null,
                      retry_hint: null,
                      result_id: r.id,
                    })
                  ),
                  ...lastRun.skipped_modes.map(
                    (s): ModeEvaluationReport => ({
                      mode: s.mode,
                      status: s.status ?? "SKIPPED",
                      reason: s.reason,
                      retry_hint: s.retry_hint ?? null,
                      result_id: null,
                    })
                  ),
                ]
            ).map((rep) => (
              <div
                key={rep.mode}
                className={`flex items-start gap-2 rounded border px-3 py-2 text-xs ${getModeBadgeStyle(rep.status)}`}
              >
                {rep.status === "COMPLETED" ? (
                  <CheckCircle2 className="h-4 w-4 shrink-0 mt-0.5" />
                ) : rep.status === "FAILED" ? (
                  <XCircle className="h-4 w-4 shrink-0 mt-0.5" />
                ) : rep.status === "DEGRADED" ? (
                  <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5" />
                ) : (
                  <SkipForward className="h-4 w-4 shrink-0 mt-0.5" />
                )}
                <div className="space-y-0.5">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono font-semibold">{rep.mode}</span>
                    <span className="rounded border border-current/30 px-1.5 py-0.5 text-[10px] font-mono uppercase">
                      {rep.status}
                    </span>
                  </div>
                  {rep.reason && <div>{rep.reason}</div>}
                  {rep.status === "COMPLETED" && !rep.reason && (
                    <div>Evaluated {lastRun.questions_evaluated} questions and saved verified metrics.</div>
                  )}
                  {rep.retry_hint && <div className="text-[11px] opacity-90">{rep.retry_hint}</div>}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Measured Benchmark Runs */}
      <div className="rounded-lg border border-border-subtle bg-surface-1 overflow-hidden">
        <div className="border-b border-border-subtle px-5 py-3.5 text-sm font-semibold">
          Measured Evaluation Runs ({results.length})
        </div>

        {results.length === 0 ? (
          <div className="p-8 text-center text-sm text-ink-secondary">
            No evaluation runs recorded yet. Select an indexed repository and click Run.
          </div>
        ) : (
          <div className="divide-y divide-border-subtle">
            {results.map((res) => {
              const isExpanded = expandedResultId === res.id;
              return (
                <div key={res.id} className="p-4 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-4">
                    <div>
                      <div className="flex items-center gap-2">
                        <span className="font-mono text-sm font-semibold">{res.run_name}</span>
                        <span className="rounded bg-accent-violet/15 px-2 py-0.5 text-[11px] font-mono text-accent-violet">
                          {res.retrieval_mode}
                        </span>
                        <span className="text-xs text-ink-muted font-mono">
                          {String(res.config_json.repo_slug ?? "")} ·{" "}
                          {String(res.config_json.questions_count ?? res.per_question_results.length)} questions
                        </span>
                      </div>
                    </div>
                    <div className="flex items-center gap-4 text-xs font-mono">
                      <div>
                        <span className="text-ink-muted">Recall@5: </span>
                        <span className="text-accent-emerald font-semibold">
                          {(res.recall_at_5 * 100).toFixed(1)}%
                        </span>
                      </div>
                      {typeof res.config_json.recall_at_10 === "number" && (
                        <div>
                          <span className="text-ink-muted">Recall@10: </span>
                          <span className="text-accent-emerald font-semibold">
                            {(Number(res.config_json.recall_at_10) * 100).toFixed(1)}%
                          </span>
                        </div>
                      )}
                      <div>
                        <span className="text-ink-muted">MRR: </span>
                        <span className="text-accent-cyan font-semibold">{res.mrr.toFixed(4)}</span>
                      </div>
                      <div>
                        <span className="text-ink-muted">Latency: </span>
                        <span>{res.retrieval_latency_ms.toFixed(1)} ms</span>
                      </div>
                      <button
                        type="button"
                        onClick={() => setExpandedResultId(isExpanded ? null : res.id)}
                        className="text-accent-cyan hover:underline cursor-pointer"
                      >
                        {isExpanded ? "Hide details" : "Details"}
                      </button>
                    </div>
                  </div>

                  {isExpanded && (
                    <div className="rounded border border-border-subtle bg-surface-0 divide-y divide-border-subtle max-h-72 overflow-y-auto">
                      {res.per_question_results.map((pq) => (
                        <div key={pq.question_id} className="p-3 text-xs space-y-1">
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-medium">{pq.question}</span>
                            <span className="font-mono shrink-0">
                              R@5: {(pq.recall_at_5 * 100).toFixed(0)}% · RR: {pq.reciprocal_rank.toFixed(2)} ·{" "}
                              {pq.latency_ms} ms
                            </span>
                          </div>
                          <div className="text-[11px] font-mono text-ink-muted">
                            Expected: {pq.ground_truth_files.join(", ")}
                          </div>
                          <div className="text-[11px] font-mono text-ink-secondary">
                            Top Retrieved: {pq.top_retrieved_files.join(", ") || "none"}
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Verified Questions Table */}
      <div className="rounded-lg border border-border-subtle bg-surface-1 overflow-hidden">
        <div className="border-b border-border-subtle px-5 py-3.5 flex items-center justify-between">
          <div className="flex items-center gap-2 text-sm font-semibold">
            <CheckCircle2 className="h-4 w-4 text-accent-emerald" />
            Verified Benchmark Dataset ({questions.length} questions)
          </div>
        </div>
        <div className="divide-y divide-border-subtle max-h-80 overflow-y-auto">
          {questions.map((q) => (
            <div key={q.id} className="px-5 py-3 text-xs space-y-1">
              <div className="flex items-center justify-between gap-2">
                <span className="font-medium">{q.question}</span>
                <span className="rounded bg-surface-2 px-2 py-0.5 text-[10px] font-mono text-ink-muted">
                  {q.category} · {q.repo_slug}
                </span>
              </div>
              <div className="text-[11px] font-mono text-ink-muted truncate">
                Files: {q.ground_truth_files.join(", ")} · Symbols: {q.ground_truth_symbols.join(", ")}
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
