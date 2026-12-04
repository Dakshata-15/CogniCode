import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import {
  AlertTriangle,
  ArrowRight,
  Code2,
  Database,
  FileCode2,
  FolderGit2,
  Server,
} from "lucide-react";
import { apiClient } from "../services/api";
import type { HealthStatus, Repository } from "../types/api";
import { StatusBadge } from "../components/StatusBadge";

export function DashboardPage() {
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [repos, setRepos] = useState<Repository[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    async function load() {
      setLoading(true);
      setError(null);
      try {
        const healthData = await apiClient.getHealth();
        if (!active) return;
        setHealth(healthData);
        if (healthData.database_connected) {
          const repoList = await apiClient.listRepositories();
          if (!active) return;
          setRepos(repoList.items);
        }
      } catch (err) {
        if (!active) return;
        setError(err instanceof Error ? err.message : "Failed to connect to CogniCode API.");
      } finally {
        if (active) setLoading(false);
      }
    }
    load();
    return () => {
      active = false;
    };
  }, []);

  const totals = useMemo(() => {
    let files = 0;
    let symbols = 0;
    const languages = new Set<string>();
    for (const r of repos) {
      const stats = r.latest_version?.stats_json;
      if (typeof stats?.files_indexed === "number") files += stats.files_indexed;
      if (typeof stats?.symbols_extracted === "number") symbols += stats.symbols_extracted;
      for (const lang of Object.keys(r.latest_version?.languages_json ?? {})) {
        languages.add(lang);
      }
    }
    return { files, symbols, languages: Array.from(languages) };
  }, [repos]);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Platform Overview</h1>
          <p className="text-sm text-ink-secondary mt-1">
            Understand Code. Connect Logic. Navigate Complexity.
          </p>
        </div>
        <Link
          to="/repositories"
          className="inline-flex items-center gap-2 rounded-md bg-accent-violet px-4 py-2 text-sm font-medium text-white hover:bg-accent-violet/90 transition-colors"
        >
          Import Repository
          <ArrowRight className="h-4 w-4" />
        </Link>
      </div>

      {error && (
        <div className="flex items-start gap-3 rounded-lg border border-rose-500/30 bg-rose-500/10 p-4 text-sm text-rose-300">
          <AlertTriangle className="h-5 w-5 shrink-0 mt-0.5" />
          <div>
            <div className="font-medium">Backend connection error</div>
            <div className="text-xs opacity-90 mt-0.5">{error}</div>
          </div>
        </div>
      )}

      {health && !health.database_connected && (
        <div className="flex items-start gap-3 rounded-lg border border-amber-500/30 bg-amber-500/10 p-4 text-sm text-amber-300">
          <AlertTriangle className="h-5 w-5 shrink-0 mt-0.5" />
          <div>
            <div className="font-medium">PostgreSQL + pgvector is not connected</div>
            <div className="text-xs opacity-90 mt-0.5">
              {health.database_error ?? "Start Docker Desktop and run `docker compose up -d` to enable persistence."}
            </div>
          </div>
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-lg border border-border-subtle bg-surface-1 p-4">
          <div className="flex items-center justify-between text-xs text-ink-muted">
            <span>System & Database</span>
            <Server className="h-4 w-4 text-accent-cyan" />
          </div>
          <div className="mt-2 text-lg font-semibold">
            {loading
              ? "Checking..."
              : health?.database_connected && health?.pgvector_enabled
                ? "Healthy"
                : "Degraded"}
          </div>
          <div className="mt-1 text-xs text-ink-secondary flex items-center gap-1.5">
            <Database className="h-3 w-3 text-accent-emerald" />
            pgvector {health?.pgvector_enabled ? "enabled" : "unavailable"}
          </div>
        </div>

        <div className="rounded-lg border border-border-subtle bg-surface-1 p-4">
          <div className="flex items-center justify-between text-xs text-ink-muted">
            <span>Imported Repositories</span>
            <FolderGit2 className="h-4 w-4 text-accent-violet" />
          </div>
          <div className="mt-2 text-lg font-semibold">{repos.length}</div>
          <div className="mt-1 text-xs text-ink-secondary">
            Commit-isolated snapshots
          </div>
        </div>

        <div className="rounded-lg border border-border-subtle bg-surface-1 p-4">
          <div className="flex items-center justify-between text-xs text-ink-muted">
            <span>Indexed Source Files</span>
            <FileCode2 className="h-4 w-4 text-accent-emerald" />
          </div>
          <div className="mt-2 text-lg font-semibold">{totals.files}</div>
          <div className="mt-1 text-xs text-ink-secondary">
            {totals.languages.length > 0
              ? totals.languages.slice(0, 4).join(", ")
              : "Python, Java, JS, TS"}
          </div>
        </div>

        <div className="rounded-lg border border-border-subtle bg-surface-1 p-4">
          <div className="flex items-center justify-between text-xs text-ink-muted">
            <span>Extracted AST Symbols</span>
            <Code2 className="h-4 w-4 text-accent-cyan" />
          </div>
          <div className="mt-2 text-lg font-semibold">{totals.symbols}</div>
          <div className="mt-1 text-xs text-ink-secondary">
            Classes, methods & Spring layers
          </div>
        </div>
      </div>

      <div className="rounded-lg border border-border-subtle bg-surface-1">
        <div className="flex items-center justify-between border-b border-border-subtle px-5 py-3.5">
          <h2 className="text-sm font-semibold">Recent Repositories</h2>
          <Link to="/repositories" className="text-xs text-accent-cyan hover:underline">
            Manage all
          </Link>
        </div>
        {repos.length === 0 ? (
          <div className="p-8 text-center text-sm text-ink-secondary">
            No repositories imported yet. Register a public GitHub repository to start AST indexing.
          </div>
        ) : (
          <div className="divide-y divide-border-subtle">
            {repos.slice(0, 5).map((repo) => (
              <div key={repo.id} className="flex items-center justify-between px-5 py-3.5 text-sm">
                <div>
                  <div className="font-medium font-mono">
                    {repo.owner}/{repo.name}
                  </div>
                  <div className="text-xs text-ink-muted mt-0.5">
                    Branch: {repo.default_branch} · Commit:{" "}
                    <span className="font-mono">
                      {repo.latest_version?.commit_sha.slice(0, 12) ?? "none"}
                    </span>
                  </div>
                </div>
                <div className="flex items-center gap-2.5">
                  {repo.latest_version && <StatusBadge status={repo.latest_version.status} />}
                  {repo.active_version_id && (
                    <Link
                      to={`/explorer?repo=${repo.id}`}
                      className="text-xs text-accent-cyan hover:underline"
                    >
                      Explore
                    </Link>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
