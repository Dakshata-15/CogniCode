import { FormEvent, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  AlertCircle,
  Code2,
  ExternalLink,
  FolderGit2,
  Plus,
  RefreshCw,
  RotateCw,
  Trash2,
} from "lucide-react";
import { ApiError, apiClient } from "../services/api";
import type { Repository } from "../types/api";
import { StatusBadge, isIngestionActive } from "../components/StatusBadge";

const GITHUB_URL_HINT = "https://github.com/owner/repository";

export function RepositoriesPage() {
  const [repos, setRepos] = useState<Repository[]>([]);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [repoUrl, setRepoUrl] = useState("");
  const [defaultBranch, setDefaultBranch] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  async function fetchRepos(silent = false) {
    if (!silent) setLoading(true);
    try {
      const data = await apiClient.listRepositories();
      setRepos(data.items);
    } catch (err) {
      if (!silent) {
        setError(err instanceof Error ? err.message : "Failed to load repositories.");
      }
    } finally {
      if (!silent) setLoading(false);
    }
  }

  useEffect(() => {
    fetchRepos();
  }, []);

  // Poll live ingestion progress while any repository snapshot is active
  useEffect(() => {
    const anyActive = repos.some((r) => isIngestionActive(r.latest_version?.status));
    if (!anyActive) return;
    const timer = window.setInterval(() => {
      fetchRepos(true);
    }, 2000);
    return () => window.clearInterval(timer);
  }, [repos]);

  async function handleImport(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setSuccessMsg(null);

    const trimmed = repoUrl.trim();
    if (!trimmed.startsWith("https://github.com/")) {
      setError("Please enter a valid public HTTPS GitHub URL (e.g. https://github.com/owner/repo).");
      return;
    }

    setSubmitting(true);
    try {
      const created = await apiClient.registerRepository(trimmed, defaultBranch);
      setRepos((prev) => [created, ...prev]);
      setRepoUrl("");
      setDefaultBranch("");
      setSuccessMsg(
        `Registered ${created.owner}/${created.name}. Background cloning and Tree-sitter AST ingestion started.`
      );
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError("Unexpected error registering repository.");
      }
    } finally {
      setSubmitting(false);
    }
  }

  async function handleReingest(repo: Repository) {
    setError(null);
    setSuccessMsg(null);
    try {
      const updated = await apiClient.reingestRepository(repo.id);
      setRepos((prev) => prev.map((r) => (r.id === repo.id ? updated : r)));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to queue re-ingestion.");
    }
  }

  async function handleDelete(repo: Repository) {
    setError(null);
    setSuccessMsg(null);
    try {
      await apiClient.deleteRepository(repo.id);
      setRepos((prev) => prev.filter((item) => item.id !== repo.id));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete repository.");
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Repositories</h1>
          <p className="text-sm text-ink-secondary mt-1">
            Import public GitHub repositories for automated cloning, Tree-sitter AST analysis, and code indexing.
          </p>
        </div>
        <button
          type="button"
          onClick={() => fetchRepos()}
          disabled={loading}
          className="inline-flex items-center gap-1.5 rounded-md border border-border-subtle bg-surface-1 px-3 py-1.5 text-xs font-medium text-ink-secondary hover:text-ink-primary transition-colors cursor-pointer"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
          Refresh
        </button>
      </div>

      <form
        onSubmit={handleImport}
        className="rounded-lg border border-border-subtle bg-surface-1 p-5 space-y-4"
      >
        <div className="text-sm font-semibold">Import Public GitHub Repository</div>
        <div className="grid grid-cols-1 gap-3 md:grid-cols-12">
          <div className="md:col-span-7">
            <label htmlFor="repo-url" className="block text-xs text-ink-secondary mb-1.5">
              GitHub Repository URL
            </label>
            <input
              id="repo-url"
              type="url"
              required
              value={repoUrl}
              onChange={(e) => setRepoUrl(e.target.value)}
              placeholder={GITHUB_URL_HINT}
              className="w-full rounded-md border border-border-subtle bg-surface-0 px-3 py-2 text-sm font-mono placeholder:text-ink-muted focus:border-accent-violet focus:outline-none"
            />
          </div>
          <div className="md:col-span-3">
            <label htmlFor="repo-branch" className="block text-xs text-ink-secondary mb-1.5">
              Default Branch (optional)
            </label>
            <input
              id="repo-branch"
              type="text"
              value={defaultBranch}
              onChange={(e) => setDefaultBranch(e.target.value)}
              placeholder="main"
              className="w-full rounded-md border border-border-subtle bg-surface-0 px-3 py-2 text-sm font-mono placeholder:text-ink-muted focus:border-accent-violet focus:outline-none"
            />
          </div>
          <div className="md:col-span-2 flex items-end">
            <button
              type="submit"
              disabled={submitting}
              className="w-full inline-flex items-center justify-center gap-1.5 rounded-md bg-accent-violet px-4 py-2 text-sm font-medium text-white hover:bg-accent-violet/90 disabled:opacity-50 transition-colors cursor-pointer"
            >
              <Plus className="h-4 w-4" />
              {submitting ? "Importing..." : "Import"}
            </button>
          </div>
        </div>

        {error && (
          <div className="flex items-center gap-2 rounded-md border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-300">
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {successMsg && (
          <div className="rounded-md border border-emerald-500/30 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-300">
            {successMsg}
          </div>
        )}
      </form>

      <div className="rounded-lg border border-border-subtle bg-surface-1 overflow-hidden">
        <div className="border-b border-border-subtle px-5 py-3.5 flex items-center justify-between">
          <h2 className="text-sm font-semibold">Registered Repositories ({repos.length})</h2>
        </div>

        {loading ? (
          <div className="p-8 text-center text-sm text-ink-secondary">Loading repositories...</div>
        ) : repos.length === 0 ? (
          <div className="p-10 text-center space-y-2">
            <FolderGit2 className="h-8 w-8 mx-auto text-ink-muted" />
            <div className="text-sm font-medium">No repositories registered</div>
            <p className="text-xs text-ink-muted">
              Enter a public GitHub URL above, such as{" "}
              <code className="text-ink-secondary">https://github.com/spring-projects/spring-petclinic</code>
            </p>
          </div>
        ) : (
          <div className="divide-y divide-border-subtle">
            {repos.map((repo) => {
              const ver = repo.latest_version;
              const active = isIngestionActive(ver?.status);
              const completed =
                repo.active_version_id !== null ||
                ver?.status === "COMPLETED" ||
                ver?.status === "READY";
              const langs = Object.entries(ver?.languages_json ?? {});

              return (
                <div
                  key={repo.id}
                  className="px-5 py-4 hover:bg-surface-2/30 transition-colors space-y-3"
                >
                  <div className="flex flex-wrap items-center justify-between gap-4">
                    <div className="space-y-1 min-w-0">
                      <div className="flex items-center gap-2.5">
                        <span className="font-mono text-sm font-semibold truncate">
                          {repo.owner}/{repo.name}
                        </span>
                        {ver && <StatusBadge status={ver.status} />}
                      </div>
                      <div className="flex flex-wrap items-center gap-3 text-xs text-ink-muted">
                        <a
                          href={repo.url}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex items-center gap-1 hover:text-accent-cyan"
                        >
                          {repo.url}
                          <ExternalLink className="h-3 w-3" />
                        </a>
                        <span>·</span>
                        <span>Branch: {repo.default_branch}</span>
                        <span>·</span>
                        <span className="font-mono">
                          Commit: {ver?.commit_sha ? ver.commit_sha.slice(0, 12) : "none"}
                        </span>
                      </div>
                    </div>

                    <div className="flex items-center gap-2">
                      {completed && (
                        <Link
                          to={`/explorer?repo=${repo.id}`}
                          className="inline-flex items-center gap-1.5 rounded-md border border-accent-cyan/40 bg-accent-cyan/10 px-2.5 py-1.5 text-xs font-medium text-accent-cyan hover:bg-accent-cyan/20 transition-colors"
                        >
                          <Code2 className="h-3.5 w-3.5" />
                          Explore
                        </Link>
                      )}
                      {!active && (
                        <button
                          type="button"
                          onClick={() => handleReingest(repo)}
                          className="inline-flex items-center gap-1.5 rounded-md border border-border-subtle px-2.5 py-1.5 text-xs text-ink-secondary hover:text-ink-primary transition-colors cursor-pointer"
                        >
                          <RotateCw className="h-3.5 w-3.5" />
                          Re-ingest
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => handleDelete(repo)}
                        className="inline-flex items-center gap-1.5 rounded-md border border-border-subtle px-2.5 py-1.5 text-xs text-ink-secondary hover:border-rose-500/40 hover:text-rose-400 transition-colors cursor-pointer"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                        Remove
                      </button>
                    </div>
                  </div>

                  {active && ver && (
                    <div className="space-y-1">
                      <div className="flex justify-between text-[11px] text-ink-muted font-mono">
                        <span>Ingestion in progress...</span>
                        <span>{ver.progress_pct}%</span>
                      </div>
                      <div className="h-1.5 w-full rounded-full bg-surface-2 overflow-hidden">
                        <div
                          className="h-full bg-accent-violet transition-all duration-300"
                          style={{ width: `${Math.max(5, ver.progress_pct)}%` }}
                        />
                      </div>
                    </div>
                  )}

                  {ver?.status === "FAILED" && ver.error_message && (
                    <div className="rounded border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-300 font-mono">
                      {ver.error_message}
                    </div>
                  )}

                  {completed && ver && (
                    <div className="flex flex-wrap items-center gap-2 text-[11px] text-ink-secondary">
                      {ver.stats_json.files_indexed !== undefined && (
                        <span className="rounded bg-surface-2 px-2 py-0.5 font-mono">
                          {ver.stats_json.files_indexed} files
                        </span>
                      )}
                      {ver.stats_json.symbols_extracted !== undefined && (
                        <span className="rounded bg-surface-2 px-2 py-0.5 font-mono">
                          {ver.stats_json.symbols_extracted} symbols
                        </span>
                      )}
                      {ver.stats_json.chunks_created !== undefined && (
                        <span className="rounded bg-surface-2 px-2 py-0.5 font-mono">
                          {ver.stats_json.chunks_created} chunks
                        </span>
                      )}
                      {langs.map(([lang, count]) => (
                        <span
                          key={lang}
                          className="rounded border border-border-subtle px-2 py-0.5 font-mono text-ink-muted"
                        >
                          {lang}: {count}
                        </span>
                      ))}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
