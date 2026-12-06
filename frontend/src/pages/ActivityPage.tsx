import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import {
  Activity,
  AlertCircle,
  ArrowRight,
  CheckCircle2,
  Clock,
  ExternalLink,
  FileDiff,
  FileMinus,
  FilePlus,
  GitCommitHorizontal,
  History,
  RefreshCw,
  RotateCw,
  ShieldCheck,
  Webhook,
} from "lucide-react";
import { apiClient } from "../services/api";
import type {
  PublicSettings,
  RenamedFile,
  Repository,
  RepositoryActivityResponse,
  SyncEvent,
  SyncStatus,
  UpdateCheckResponse,
} from "../types/api";
import { StatusBadge } from "../components/StatusBadge";

const SYNC_STATUS_STYLES: Record<SyncStatus, { label: string; classes: string }> = {
  PENDING: {
    label: "Pending",
    classes: "bg-slate-500/15 text-slate-300 border-slate-500/30",
  },
  IN_PROGRESS: {
    label: "Syncing",
    classes: "bg-cyan-500/15 text-cyan-300 border-cyan-500/30",
  },
  COMPLETED: {
    label: "Completed",
    classes: "bg-emerald-500/15 text-emerald-400 border-emerald-500/30",
  },
  FAILED: {
    label: "Failed",
    classes: "bg-rose-500/15 text-rose-400 border-rose-500/30",
  },
};

function SyncStatusBadge({ status }: { status: SyncStatus }) {
  const meta = SYNC_STATUS_STYLES[status];
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 text-[11px] font-medium ${meta.classes}`}
    >
      <span
        className={`h-1.5 w-1.5 rounded-full bg-current ${
          status === "PENDING" || status === "IN_PROGRESS" ? "animate-pulse" : ""
        }`}
      />
      {meta.label}
    </span>
  );
}

function shortSha(sha: string | null | undefined): string {
  if (!sha) return "—";
  return sha.slice(0, 8);
}

function formatDateTime(value: string | null | undefined): string {
  if (!value) return "Never";
  try {
    return new Date(value).toLocaleString();
  } catch {
    return value;
  }
}

function ChangedFilesPanel({
  title,
  added,
  modified,
  deleted,
  renamed,
  repoId,
}: {
  title: string;
  added: string[];
  modified: string[];
  deleted: string[];
  renamed: RenamedFile[];
  repoId: string;
}) {
  const total = added.length + modified.length + deleted.length + renamed.length;
  return (
    <div className="rounded-lg border border-border-subtle bg-surface-1 p-4 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="text-xs font-semibold">{title}</div>
        <div className="flex flex-wrap items-center gap-2 text-[11px] font-mono">
          <span className="inline-flex items-center gap-1 rounded bg-emerald-500/15 px-2 py-0.5 text-emerald-400">
            <FilePlus className="h-3 w-3" />+{added.length} added
          </span>
          <span className="inline-flex items-center gap-1 rounded bg-amber-500/15 px-2 py-0.5 text-amber-300">
            <FileDiff className="h-3 w-3" />~{modified.length} modified
          </span>
          <span className="inline-flex items-center gap-1 rounded bg-rose-500/15 px-2 py-0.5 text-rose-400">
            <FileMinus className="h-3 w-3" />-{deleted.length} deleted
          </span>
          <span className="inline-flex items-center gap-1 rounded bg-cyan-500/15 px-2 py-0.5 text-cyan-300">
            <ArrowRight className="h-3 w-3" />
            {renamed.length} renamed
          </span>
        </div>
      </div>

      {total === 0 ? (
        <div className="rounded-md border border-border-subtle bg-surface-0 px-3 py-3 text-xs text-ink-muted">
          No file-level changes recorded for this snapshot.
        </div>
      ) : (
        <div className="max-h-60 overflow-y-auto space-y-1.5 rounded-md border border-border-subtle bg-surface-0 p-2.5 text-xs font-mono">
          {added.map((path) => (
            <div key={`add:${path}`} className="flex items-center justify-between gap-2 text-emerald-300">
              <span className="truncate">+ {path}</span>
              <Link
                to={`/explorer?repo=${encodeURIComponent(repoId)}&file=${encodeURIComponent(path)}`}
                className="shrink-0 text-[10px] font-sans text-accent-cyan hover:underline"
              >
                Open
              </Link>
            </div>
          ))}
          {modified.map((path) => (
            <div key={`mod:${path}`} className="flex items-center justify-between gap-2 text-amber-200">
              <span className="truncate">~ {path}</span>
              <Link
                to={`/explorer?repo=${encodeURIComponent(repoId)}&file=${encodeURIComponent(path)}`}
                className="shrink-0 text-[10px] font-sans text-accent-cyan hover:underline"
              >
                Open
              </Link>
            </div>
          ))}
          {renamed.map((item) => (
            <div
              key={`ren:${item.old_path}->${item.new_path}`}
              className="flex items-center justify-between gap-2 text-cyan-300"
            >
              <span className="truncate">
                {item.old_path} → {item.new_path}
              </span>
              <Link
                to={`/explorer?repo=${encodeURIComponent(repoId)}&file=${encodeURIComponent(item.new_path)}`}
                className="shrink-0 text-[10px] font-sans text-accent-cyan hover:underline"
              >
                Open
              </Link>
            </div>
          ))}
          {deleted.map((path) => (
            <div key={`del:${path}`} className="flex items-center justify-between gap-2 text-rose-300">
              <span className="truncate">- {path}</span>
              <span className="shrink-0 text-[10px] font-sans text-ink-muted">removed</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export function ActivityPage() {
  const [searchParams] = useSearchParams();
  const [repos, setRepos] = useState<Repository[]>([]);
  const [selectedRepoId, setSelectedRepoId] = useState<string>("");
  const [activity, setActivity] = useState<RepositoryActivityResponse | null>(null);
  const [updateCheck, setUpdateCheck] = useState<UpdateCheckResponse | null>(null);
  const [selectedEventId, setSelectedEventId] = useState<string>("");
  const [settings, setSettings] = useState<PublicSettings | null>(null);

  const [loading, setLoading] = useState(false);
  const [checking, setChecking] = useState(false);
  const [syncingTrigger, setSyncingTrigger] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    apiClient
      .listRepositories()
      .then((res) => {
        setRepos(res.items);
        const paramRepo = searchParams.get("repo");
        if (paramRepo && res.items.some((r) => r.id === paramRepo)) {
          setSelectedRepoId(paramRepo);
        } else if (res.items.length > 0) {
          const ready = res.items.find(
            (r) =>
              r.latest_version?.status === "COMPLETED" ||
              r.latest_version?.status === "READY"
          );
          setSelectedRepoId((ready ?? res.items[0]).id);
        }
      })
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load repositories."));

    apiClient.getSettings().then(setSettings).catch(() => {});
  }, [searchParams]);

  async function loadActivity(repoId: string, silent = false) {
    if (!repoId) return;
    if (!silent) setLoading(true);
    try {
      const data = await apiClient.getRepositoryActivity(repoId);
      setActivity(data);
      if (data.sync_history.length > 0) {
        setSelectedEventId((prev) =>
          prev && data.sync_history.some((e) => e.id === prev) ? prev : data.sync_history[0].id
        );
      } else {
        setSelectedEventId("");
      }
    } catch (err) {
      if (!silent) {
        setError(err instanceof Error ? err.message : "Failed to load repository activity.");
      }
    } finally {
      if (!silent) setLoading(false);
    }
  }

  useEffect(() => {
    setUpdateCheck(null);
    setNotice(null);
    setError(null);
    if (selectedRepoId) {
      loadActivity(selectedRepoId);
    } else {
      setActivity(null);
    }
  }, [selectedRepoId]);

  const isSyncActive =
    activity?.current_sync?.status === "PENDING" ||
    activity?.current_sync?.status === "IN_PROGRESS";

  // Poll sync progress automatically while a background sync job is active
  useEffect(() => {
    if (!selectedRepoId || !isSyncActive) return;
    const timer = window.setInterval(() => {
      loadActivity(selectedRepoId, true);
    }, 2000);
    return () => window.clearInterval(timer);
  }, [selectedRepoId, isSyncActive]);

  async function handleCheckUpdates() {
    if (!selectedRepoId) return;
    setChecking(true);
    setError(null);
    setNotice(null);
    try {
      const res = await apiClient.checkRepositoryUpdates(selectedRepoId);
      setUpdateCheck(res);
      if (res.has_updates) {
        setNotice(
          `Update available on ${res.branch}: ${res.total_commits_ahead} commit(s) ahead (${shortSha(
            res.indexed_commit_sha
          )} → ${shortSha(res.remote_commit_sha)}).`
        );
      } else {
        setNotice(`Repository is up to date at commit ${shortSha(res.remote_commit_sha)}.`);
      }
      await loadActivity(selectedRepoId, true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to check GitHub for updates.");
    } finally {
      setChecking(false);
    }
  }

  async function handleSyncNow() {
    if (!selectedRepoId) return;
    setSyncingTrigger(true);
    setError(null);
    setNotice(null);
    try {
      const res = await apiClient.triggerRepositorySync(selectedRepoId, false);
      setNotice(res.message);
      await loadActivity(selectedRepoId, true);
      if (res.sync_event) {
        setSelectedEventId(res.sync_event.id);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to trigger synchronization.");
    } finally {
      setSyncingTrigger(false);
    }
  }

  const selectedEvent: SyncEvent | null = useMemo(() => {
    if (!activity) return null;
    return (
      activity.sync_history.find((e) => e.id === selectedEventId) ??
      activity.latest_sync_event ??
      null
    );
  }, [activity, selectedEventId]);

  const activeSync = activity?.current_sync ?? activity?.latest_sync_event ?? null;
  const remoteSha = updateCheck?.remote_commit_sha ?? activity?.remote_head_sha ?? null;
  const indexedSha = activity?.indexed_commit_sha ?? null;
  const hasUpdates =
    updateCheck?.has_updates ??
    Boolean(remoteSha && indexedSha && remoteSha !== indexedSha);

  const displayedAdded = selectedEvent?.added_files ?? [];
  const displayedModified = selectedEvent?.modified_files ?? [];
  const displayedDeleted = selectedEvent?.deleted_files ?? [];
  const displayedRenamed = selectedEvent?.renamed_files ?? [];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold tracking-tight flex items-center gap-2">
            <Activity className="h-5 w-5 text-accent-violet" />
            Repository Activity & Incremental Sync
          </h1>
          <p className="text-xs text-ink-secondary mt-1">
            Track upstream GitHub commits, inspect file-level diffs, reuse unchanged embeddings, and trigger manual or webhook sync.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label="Select repository"
            value={selectedRepoId}
            onChange={(e) => setSelectedRepoId(e.target.value)}
            className="rounded-md border border-border-subtle bg-surface-1 px-3 py-1.5 text-xs font-mono text-ink-primary focus:border-accent-violet focus:outline-none"
          >
            {repos.length === 0 ? (
              <option value="">No repositories</option>
            ) : (
              repos.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.owner}/{r.name} ({r.default_branch})
                </option>
              ))
            )}
          </select>

          <button
            type="button"
            onClick={handleCheckUpdates}
            disabled={!selectedRepoId || checking}
            className="inline-flex items-center gap-1.5 rounded-md border border-border-subtle bg-surface-1 px-3 py-1.5 text-xs font-medium text-ink-primary hover:bg-surface-2 disabled:opacity-50 transition-colors cursor-pointer"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${checking ? "animate-spin" : ""}`} />
            {checking ? "Checking..." : "Check for Updates"}
          </button>

          <button
            type="button"
            onClick={handleSyncNow}
            disabled={!selectedRepoId || syncingTrigger || isSyncActive}
            className="inline-flex items-center gap-1.5 rounded-md bg-accent-violet px-3.5 py-1.5 text-xs font-medium text-white hover:bg-accent-violet/90 disabled:opacity-50 transition-colors cursor-pointer"
          >
            <RotateCw className={`h-3.5 w-3.5 ${syncingTrigger || isSyncActive ? "animate-spin" : ""}`} />
            {isSyncActive ? "Syncing..." : syncingTrigger ? "Starting..." : "Sync Now"}
          </button>
        </div>
      </div>

      {error && (
        <div className="flex items-start gap-2 rounded-lg border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-xs text-rose-300">
          <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" />
          <div>
            <div className="font-semibold">Synchronization / GitHub API Error</div>
            <div className="mt-0.5 text-rose-200/90">{error}</div>
          </div>
        </div>
      )}

      {notice && (
        <div className="flex items-center gap-2 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-4 py-2.5 text-xs text-emerald-300">
          <CheckCircle2 className="h-4 w-4 shrink-0" />
          <span>{notice}</span>
        </div>
      )}

      {activeSync?.status === "FAILED" && activeSync.error_message && (
        <div className="flex items-start gap-2 rounded-lg border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-xs text-rose-300">
          <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" />
          <div>
            <div className="font-semibold">
              Latest Synchronization Failed ({shortSha(activeSync.to_commit_sha)})
            </div>
            <div className="mt-0.5 text-rose-200/90">{activeSync.error_message}</div>
          </div>
        </div>
      )}

      {loading && !activity ? (
        <div className="rounded-lg border border-border-subtle bg-surface-1 p-8 text-center text-xs text-ink-muted">
          Loading repository activity...
        </div>
      ) : !activity ? (
        <div className="rounded-lg border border-border-subtle bg-surface-1 p-8 text-center text-xs text-ink-muted">
          Import a GitHub repository in{" "}
          <Link to="/repositories" className="text-accent-violet hover:underline">
            Repositories
          </Link>{" "}
          to track commits and incremental updates.
        </div>
      ) : (
        <>
          {/* Summary KPI Cards */}
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-lg border border-border-subtle bg-surface-1 p-4 space-y-1.5">
              <div className="flex items-center justify-between text-[11px] text-ink-muted">
                <span>Latest GitHub Commit</span>
                {remoteSha && (
                  <span
                    className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${
                      hasUpdates
                        ? "bg-amber-500/15 text-amber-300"
                        : "bg-emerald-500/15 text-emerald-400"
                    }`}
                  >
                    {hasUpdates ? "Update available" : "Up to date"}
                  </span>
                )}
              </div>
              <div className="font-mono text-sm font-semibold text-ink-primary flex items-center gap-1.5">
                <GitCommitHorizontal className="h-4 w-4 text-accent-cyan" />
                {shortSha(remoteSha)}
              </div>
              <div className="text-[11px] text-ink-muted">
                Checked: {formatDateTime(updateCheck?.checked_at ?? activity.remote_checked_at)}
              </div>
            </div>

            <div className="rounded-lg border border-border-subtle bg-surface-1 p-4 space-y-1.5">
              <div className="text-[11px] text-ink-muted">Latest Indexed Commit</div>
              <div className="font-mono text-sm font-semibold text-ink-primary flex items-center gap-1.5">
                <GitCommitHorizontal className="h-4 w-4 text-accent-violet" />
                {shortSha(indexedSha)}
              </div>
              <div className="text-[11px] text-ink-muted font-mono truncate">
                {indexedSha ?? "Not yet indexed"}
              </div>
            </div>

            <div className="rounded-lg border border-border-subtle bg-surface-1 p-4 space-y-1.5">
              <div className="text-[11px] text-ink-muted">Last Successful Sync</div>
              <div className="text-xs font-semibold text-ink-primary flex items-center gap-1.5">
                <Clock className="h-4 w-4 text-accent-emerald shrink-0" />
                <span className="truncate">{formatDateTime(activity.last_successful_sync_at)}</span>
              </div>
              <div className="text-[11px] text-ink-muted">
                Branch: <span className="font-mono">{activity.repository.default_branch}</span>
              </div>
            </div>

            <div className="rounded-lg border border-border-subtle bg-surface-1 p-4 space-y-2">
              <div className="flex items-center justify-between text-[11px] text-ink-muted">
                <span>Sync Status & Progress</span>
                {activeSync ? (
                  <SyncStatusBadge status={activeSync.status} />
                ) : (
                  <span className="text-ink-muted">Idle</span>
                )}
              </div>
              <div className="h-2 w-full rounded-full bg-surface-2 overflow-hidden">
                <div
                  className={`h-full transition-all duration-300 ${
                    activeSync?.status === "FAILED"
                      ? "bg-rose-500"
                      : activeSync?.status === "COMPLETED"
                        ? "bg-accent-emerald"
                        : "bg-accent-violet"
                  }`}
                  style={{ width: `${activeSync ? activeSync.progress_pct : 0}%` }}
                />
              </div>
              <div className="text-[11px] text-ink-muted flex justify-between font-mono">
                <span>{activeSync ? activeSync.trigger_type : "NO RUNS"}</span>
                <span>{activeSync ? `${activeSync.progress_pct}%` : "0%"}</span>
              </div>
            </div>
          </div>

          {/* Live Pending Update Preview when Check for Updates detects new commits */}
          {updateCheck && updateCheck.has_updates && (
            <div className="rounded-lg border border-amber-500/30 bg-amber-500/5 p-4 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <div className="text-sm font-semibold text-amber-200">
                    Pending Upstream Changes ({updateCheck.total_commits_ahead} commit(s) ahead)
                  </div>
                  <div className="text-xs text-ink-secondary mt-0.5 font-mono">
                    {shortSha(updateCheck.indexed_commit_sha)} → {shortSha(updateCheck.remote_commit_sha)}
                    {updateCheck.remote_commit.message
                      ? ` · ${updateCheck.remote_commit.message}`
                      : ""}
                  </div>
                </div>
                <button
                  type="button"
                  onClick={handleSyncNow}
                  disabled={syncingTrigger || isSyncActive}
                  className="inline-flex items-center gap-1.5 rounded-md bg-accent-violet px-3 py-1.5 text-xs font-medium text-white hover:bg-accent-violet/90 disabled:opacity-50 cursor-pointer"
                >
                  <RotateCw className="h-3.5 w-3.5" />
                  Sync Changes Now
                </button>
              </div>

              {updateCheck.commits.length > 0 && (
                <div className="space-y-1.5">
                  <div className="text-[11px] font-semibold text-ink-secondary">
                    Upstream Commits
                  </div>
                  <div className="max-h-36 overflow-y-auto space-y-1 rounded-md border border-border-subtle bg-surface-0 p-2.5 text-xs">
                    {updateCheck.commits.map((c) => (
                      <div key={c.sha} className="flex items-center justify-between gap-3">
                        <div className="min-w-0 truncate">
                          <span className="font-mono text-accent-cyan mr-2">{shortSha(c.sha)}</span>
                          <span className="text-ink-primary">{c.message ?? "Commit"}</span>
                        </div>
                        <span className="shrink-0 text-[11px] text-ink-muted">
                          {c.author ?? "unknown"}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              <ChangedFilesPanel
                title="Pending Changed Files Preview"
                added={updateCheck.added_files}
                modified={updateCheck.modified_files}
                deleted={updateCheck.deleted_files}
                renamed={updateCheck.renamed_files}
                repoId={activity.repository.id}
              />
            </div>
          )}

          {/* Selected Sync Event Changed File Counts + File List */}
          {selectedEvent && (
            <ChangedFilesPanel
              title={`Sync Run File Diff (${selectedEvent.trigger_type} · ${shortSha(
                selectedEvent.from_commit_sha
              )} → ${shortSha(selectedEvent.to_commit_sha)})`}
              added={displayedAdded}
              modified={displayedModified}
              deleted={displayedDeleted}
              renamed={displayedRenamed}
              repoId={activity.repository.id}
            />
          )}

          {/* Sync History & Indexed Commit Version History */}
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            {/* Sync Events */}
            <div className="rounded-lg border border-border-subtle bg-surface-1 p-5 space-y-3">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2 text-sm font-semibold">
                  <History className="h-4 w-4 text-accent-violet" />
                  Synchronization History
                </div>
                <span className="text-[11px] text-ink-muted font-mono">
                  {activity.sync_history.length} event(s)
                </span>
              </div>

              {activity.sync_history.length === 0 ? (
                <div className="rounded-md border border-border-subtle bg-surface-0 p-4 text-xs text-ink-muted">
                  No incremental synchronization events yet. Click{" "}
                  <span className="text-ink-primary font-medium">Check for Updates</span> or{" "}
                  <span className="text-ink-primary font-medium">Sync Now</span> to run a sync.
                </div>
              ) : (
                <div className="space-y-2 max-h-96 overflow-y-auto pr-1">
                  {activity.sync_history.map((ev) => {
                    const isSelected = ev.id === selectedEvent?.id;
                    const reusedEmb =
                      typeof ev.stats_json?.embeddings_reused === "number"
                        ? ev.stats_json.embeddings_reused
                        : null;
                    const reusedFiles =
                      typeof ev.stats_json?.files_reused === "number"
                        ? ev.stats_json.files_reused
                        : null;
                    return (
                      <button
                        key={ev.id}
                        type="button"
                        onClick={() => setSelectedEventId(ev.id)}
                        className={`w-full text-left rounded-md border p-3 transition-colors cursor-pointer space-y-1.5 ${
                          isSelected
                            ? "border-accent-violet/50 bg-accent-violet/10"
                            : "border-border-subtle bg-surface-0 hover:bg-surface-2/50"
                        }`}
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex items-center gap-2 text-xs">
                            <span className="rounded bg-surface-2 px-1.5 py-0.5 font-mono text-[10px] text-ink-secondary">
                              {ev.trigger_type}
                            </span>
                            <span className="font-mono font-medium text-ink-primary">
                              {shortSha(ev.from_commit_sha)} → {shortSha(ev.to_commit_sha)}
                            </span>
                          </div>
                          <SyncStatusBadge status={ev.status} />
                        </div>

                        {ev.commit_message && (
                          <div className="text-xs text-ink-primary truncate">{ev.commit_message}</div>
                        )}

                        {ev.change_summary && (
                          <div className="text-[11px] text-ink-secondary">{ev.change_summary}</div>
                        )}

                        {ev.error_message && (
                          <div className="text-[11px] text-rose-300 truncate">{ev.error_message}</div>
                        )}

                        <div className="flex flex-wrap items-center justify-between gap-2 text-[10px] font-mono text-ink-muted pt-0.5">
                          <span>
                            +{ev.added_files.length} ~{ev.modified_files.length} -
                            {ev.deleted_files.length} ↻{ev.renamed_files.length}
                            {reusedFiles !== null ? ` · ${reusedFiles} files reused` : ""}
                            {reusedEmb !== null ? ` · ${reusedEmb} emb reused` : ""}
                          </span>
                          <span>{formatDateTime(ev.completed_at ?? ev.created_at)}</span>
                        </div>
                      </button>
                    );
                  })}
                </div>
              )}
            </div>

            {/* Commit / Snapshot Version History */}
            <div className="rounded-lg border border-border-subtle bg-surface-1 p-5 space-y-3">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2 text-sm font-semibold">
                  <GitCommitHorizontal className="h-4 w-4 text-accent-cyan" />
                  Commit & Version Snapshot History
                </div>
                <span className="text-[11px] text-ink-muted font-mono">
                  {activity.versions.length} snapshot(s)
                </span>
              </div>

              {activity.versions.length === 0 ? (
                <div className="rounded-md border border-border-subtle bg-surface-0 p-4 text-xs text-ink-muted">
                  No indexed commit versions found.
                </div>
              ) : (
                <div className="space-y-2 max-h-96 overflow-y-auto pr-1">
                  {activity.versions.map((ver) => {
                    const isActive = ver.id === activity.repository.active_version_id;
                    return (
                      <div
                        key={ver.id}
                        className="rounded-md border border-border-subtle bg-surface-0 p-3 space-y-1.5"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex items-center gap-2">
                            <span className="font-mono text-xs font-semibold text-ink-primary">
                              {shortSha(ver.commit_sha)}
                            </span>
                            {isActive && (
                              <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-medium text-emerald-400">
                                Active
                              </span>
                            )}
                            {Boolean(ver.stats_json?.incremental) && (
                              <span className="rounded bg-violet-500/15 px-1.5 py-0.5 text-[10px] font-medium text-violet-300">
                                Incremental
                              </span>
                            )}
                          </div>
                          <StatusBadge status={ver.status} />
                        </div>

                        <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-ink-muted font-mono">
                          <span>
                            {ver.stats_json.files_indexed ?? 0} files ·{" "}
                            {ver.stats_json.symbols_extracted ?? 0} symbols ·{" "}
                            {ver.stats_json.chunks_created ?? 0} chunks
                          </span>
                          <span>{formatDateTime(ver.indexed_at ?? ver.created_at)}</span>
                        </div>

                        {ver.error_message && (
                          <div className="text-[11px] text-rose-300">{ver.error_message}</div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          </div>

          {/* Webhook Integration Info */}
          <div className="rounded-lg border border-border-subtle bg-surface-1 p-4 flex flex-wrap items-center justify-between gap-4 text-xs">
            <div className="flex items-start gap-2.5">
              <Webhook className="h-4 w-4 text-accent-violet shrink-0 mt-0.5" />
              <div>
                <div className="font-semibold text-ink-primary">
                  GitHub Push Webhook Endpoint
                </div>
                <div className="text-ink-secondary mt-0.5">
                  Configure GitHub to send <span className="font-mono">push</span> events to{" "}
                  <code className="rounded bg-surface-2 px-1.5 py-0.5 font-mono text-[11px]">
                    POST /api/v1/webhooks/github
                  </code>{" "}
                  with HMAC SHA-256 header{" "}
                  <code className="rounded bg-surface-2 px-1.5 py-0.5 font-mono text-[11px]">
                    X-Hub-Signature-256
                  </code>{" "}
                  and{" "}
                  <code className="rounded bg-surface-2 px-1.5 py-0.5 font-mono text-[11px]">
                    X-GitHub-Delivery
                  </code>
                  .
                </div>
              </div>
            </div>
            <div className="flex items-center gap-3 shrink-0">
              <span
                className={`inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-[11px] font-medium ${
                  settings?.webhook_secret_configured
                    ? "border-emerald-500/30 bg-emerald-500/15 text-emerald-300"
                    : "border-amber-500/30 bg-amber-500/15 text-amber-300"
                }`}
              >
                <ShieldCheck className="h-3.5 w-3.5" />
                {settings?.webhook_secret_configured
                  ? "Webhook Secret Configured"
                  : "Webhook Secret Not Configured"}
              </span>
              <a
                href={activity.repository.url}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 text-accent-cyan hover:underline"
              >
                GitHub Repo
                <ExternalLink className="h-3.5 w-3.5" />
              </a>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
