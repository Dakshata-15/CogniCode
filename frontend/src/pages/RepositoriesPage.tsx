import { FormEvent, useEffect, useState } from "react";
import {
  AlertCircle,
  ExternalLink,
  FolderGit2,
  Plus,
  RefreshCw,
  Trash2,
} from "lucide-react";
import { ApiError, apiClient } from "../services/api";
import type { Repository } from "../types/api";
import { StatusBadge } from "../components/StatusBadge";

const GITHUB_URL_HINT = "https://github.com/owner/repository";

export function RepositoriesPage() {
  const [repos, setRepos] = useState<Repository[]>([]);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [repoUrl, setRepoUrl] = useState("");
  const [defaultBranch, setDefaultBranch] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  async function fetchRepos() {
    setLoading(true);
    setError(null);
    try {
      const data = await apiClient.listRepositories();
      setRepos(data.items);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load repositories.");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    fetchRepos();
  }, []);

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
        `Registered ${created.owner}/${created.name}. Initial snapshot queued (Phase 2 adds Git cloning & AST parsing).`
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
            Import public GitHub repositories for AST analysis, hybrid RAG indexing, and change tracking.
          </p>
        </div>
        <button
          type="button"
          onClick={fetchRepos}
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
            {repos.map((repo) => (
              <div
                key={repo.id}
                className="flex flex-wrap items-center justify-between gap-4 px-5 py-4 hover:bg-surface-2/40 transition-colors"
              >
                <div className="space-y-1 min-w-0">
                  <div className="flex items-center gap-2.5">
                    <span className="font-mono text-sm font-semibold truncate">
                      {repo.owner}/{repo.name}
                    </span>
                    {repo.latest_version && <StatusBadge status={repo.latest_version.status} />}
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
                      Snapshot: {repo.latest_version?.commit_sha ?? "none"}
                    </span>
                  </div>
                </div>

                <button
                  type="button"
                  onClick={() => handleDelete(repo)}
                  className="inline-flex items-center gap-1.5 rounded-md border border-border-subtle px-2.5 py-1.5 text-xs text-ink-secondary hover:border-rose-500/40 hover:text-rose-400 transition-colors cursor-pointer"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                  Remove
                </button>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
