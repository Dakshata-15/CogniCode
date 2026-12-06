import { useEffect, useId, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import {
  Activity,
  AlertCircle,
  ArrowRight,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  Copy,
  ExternalLink,
  FileDiff,
  FileMinus,
  FilePlus,
  GitCommitHorizontal,
  History,
  Info,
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
    classes: "bg-slate-500/15 text-slate-500 border-slate-500/30",
  },
  IN_PROGRESS: {
    label: "Syncing",
    classes: "bg-cyan-500/15 text-cyan-500 border-cyan-500/30",
  },
  COMPLETED: {
    label: "Completed",
    classes: "bg-emerald-500/15 text-emerald-500 border-emerald-500/30",
  },
  FAILED: {
    label: "Failed",
    classes: "bg-rose-500/15 text-rose-500 border-rose-500/30",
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

/**
 * Format timestamps consistently as e.g. "6 Dec 2026, 12:09 PM".
 */
function formatDateTime(value: string | null | undefined): string {
  if (!value) return "Never";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;

  const parts = new Intl.DateTimeFormat("en-US", {
    day: "numeric",
    month: "short",
    year: "numeric",
    hour: "numeric",
    minute: "2-digit",
    hour12: true,
  }).formatToParts(date);

  const byType = new Map(parts.map((p) => [p.type, p.value]));
  const day = byType.get("day");
  const month = byType.get("month");
  const year = byType.get("year");
  const hour = byType.get("hour");
  const minute = byType.get("minute");
  const dayPeriod = (byType.get("dayPeriod") ?? "").toUpperCase();

  if (!day || !month || !year || !hour || !minute || !dayPeriod) {
    return value;
  }
  return `${day} ${month} ${year}, ${hour}:${minute} ${dayPeriod}`;
}

function InfoTooltip({
  text,
  label,
  align = "left",
}: {
  text: string;
  label: string;
  align?: "left" | "right";
}) {
  const [open, setOpen] = useState(false);
  const tooltipId = useId();

  return (
    <span className="relative inline-flex items-center group">
      <button
        type="button"
        aria-label={label}
        aria-describedby={tooltipId}
        aria-expanded={open}
        onClick={() => setOpen((prev) => !prev)}
        onBlur={() => setOpen(false)}
        className="inline-flex items-center justify-center rounded-full p-0.5 text-ink-muted hover:text-ink-primary focus:outline-none focus-visible:ring-2 focus-visible:ring-accent-violet cursor-pointer"
      >
        <Info className="h-3.5 w-3.5" />
      </button>
      <span
        id={tooltipId}
        role="tooltip"
        className={`pointer-events-none absolute bottom-full z-30 mb-2 w-60 rounded-md border border-border-subtle bg-surface-2 px-2.5 py-2 text-[11px] font-normal leading-relaxed text-ink-primary shadow-lg transition-opacity duration-150 ${
          align === "right" ? "right-0" : "left-1/2 -translate-x-1/2"
        } ${
          open
            ? "opacity-100"
            : "opacity-0 group-hover:opacity-100 group-focus-within:opacity-100"
        }`}
      >
        {text}
      </span>
    </span>
  );
}

function CommitShaBadge({
  sha,
  emptyLabel = "Not available",
  accentClass = "text-accent-violet",
}: {
  sha: string | null | undefined;
  emptyLabel?: string;
  accentClass?: string;
}) {
  const [copied, setCopied] = useState(false);

  if (!sha) {
    return (
      <div className="font-mono text-sm font-semibold text-ink-muted flex items-center gap-1.5">
        <GitCommitHorizontal className={`h-4 w-4 ${accentClass}`} />
        <span>{emptyLabel}</span>
      </div>
    );
  }

  async function handleCopy() {
    if (!sha) return;
    try {
      await navigator.clipboard.writeText(sha);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      // Clipboard API unavailable in non-secure contexts
    }
  }

  return (
    <div className="flex flex-wrap items-center gap-2">
      <span
        title={`Complete SHA: ${sha}`}
        className="font-mono text-sm font-semibold text-ink-primary flex items-center gap-1.5"
      >
        <GitCommitHorizontal className={`h-4 w-4 ${accentClass}`} />
        {shortSha(sha)}
      </span>
      <button
        type="button"
        onClick={handleCopy}
        aria-label={`Copy complete commit SHA ${sha}`}
        title={`Copy complete SHA: ${sha}`}
        className="inline-flex items-center gap-1 rounded border border-border-subtle bg-surface-0 px-1.5 py-0.5 text-[10px] font-medium text-ink-secondary hover:text-ink-primary hover:bg-surface-2 focus:outline-none focus-visible:ring-2 focus-visible:ring-accent-violet cursor-pointer"
      >
        {copied ? (
          <>
            <Check className="h-3 w-3 text-emerald-500" />
            Copied
          </>
        ) : (
          <>
            <Copy className="h-3 w-3" />
            Copy SHA
          </>
        )}
      </button>
    </div>
  );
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
        <div className="text-xs font-semibold text-ink-primary">{title}</div>
        <div className="flex flex-wrap items-center gap-2 text-[11px] font-mono">
          <span
            title="New files introduced in this commit"
            className="inline-flex items-center gap-1 rounded bg-emerald-500/15 px-2 py-0.5 text-emerald-500"
          >
            <FilePlus className="h-3 w-3" />+{added.length} added
          </span>
          <span
            title="Existing files whose content changed"
            className="inline-flex items-center gap-1 rounded bg-amber-500/15 px-2 py-0.5 text-amber-500"
          >
            <FileDiff className="h-3 w-3" />~{modified.length} modified
          </span>
          <span
            title="Files removed from the repository"
            className="inline-flex items-center gap-1 rounded bg-rose-500/15 px-2 py-0.5 text-rose-500"
          >
            <FileMinus className="h-3 w-3" />-{deleted.length} deleted
          </span>
          <span
            title="Files moved or renamed between paths"
            className="inline-flex items-center gap-1 rounded bg-cyan-500/15 px-2 py-0.5 text-cyan-500"
          >
            <ArrowRight className="h-3 w-3" />
            {renamed.length} renamed
          </span>
        </div>
      </div>

      {total === 0 ? (
        <div className="rounded-md border border-border-subtle bg-surface-0 px-3 py-3 text-xs text-ink-muted">
          No file-level changes were needed for this check or sync run.
        </div>
      ) : (
        <div className="max-h-60 overflow-y-auto space-y-1.5 rounded-md border border-border-subtle bg-surface-0 p-2.5 text-xs font-mono">
          {added.map((path) => (
            <div key={`add:${path}`} className="flex items-center justify-between gap-2 text-emerald-500">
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
            <div key={`mod:${path}`} className="flex items-center justify-between gap-2 text-amber-500">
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
              className="flex items-center justify-between gap-2 text-cyan-500"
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
            <div key={`del:${path}`} className="flex items-center justify-between gap-2 text-rose-500">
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
  const [showWebhookGuide, setShowWebhookGuide] = useState(false);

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
          )} → ${shortSha(res.remote_commit_sha)}). Click Sync Now to update CogniCode's index.`
        );
      } else {
        setNotice(
          "You're up to date! GitHub and CogniCode are using the same commit. No changes need to be synced."
        );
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
      if (res.status === "up_to_date") {
        setNotice(
          "You're up to date! GitHub and CogniCode are using the same commit. No changes need to be synced."
        );
      } else {
        setNotice(res.message);
      }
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
  const confirmedUpToDate = Boolean(remoteSha && indexedSha && remoteSha === indexedSha && !isSyncActive);

  const displayedAdded = selectedEvent?.added_files ?? [];
  const displayedModified = selectedEvent?.modified_files ?? [];
  const displayedDeleted = selectedEvent?.deleted_files ?? [];
  const displayedRenamed = selectedEvent?.renamed_files ?? [];

  const syncCountLabel =
    !activity || activity.sync_history.length === 0
      ? "No incremental syncs yet"
      : activity.sync_history.length === 1
        ? "1 incremental sync"
        : `${activity.sync_history.length} incremental syncs`;

  const publicWebhookUrl = useMemo(() => {
    const isLocalHost = (hostname: string) =>
      hostname === "localhost" || hostname === "127.0.0.1" || hostname === "::1";

    const apiBase = import.meta.env.VITE_API_BASE_URL;
    if (typeof apiBase === "string" && apiBase.startsWith("https://")) {
      try {
        const parsed = new URL(apiBase);
        if (!isLocalHost(parsed.hostname)) {
          return `${parsed.origin}/api/v1/webhooks/github`;
        }
      } catch {
        // Ignore malformed VITE_API_BASE_URL
      }
    }

    if (
      typeof window !== "undefined" &&
      window.location.protocol === "https:" &&
      !isLocalHost(window.location.hostname)
    ) {
      return `${window.location.origin}/api/v1/webhooks/github`;
    }

    return null;
  }, []);

  const initialImportAt = useMemo(() => {
    if (!activity || activity.versions.length === 0) return null;
    const chronological = [...activity.versions].reverse();
    const initial =
      chronological.find(
        (v) =>
          (v.status === "COMPLETED" || v.status === "READY") &&
          !Boolean(v.stats_json?.incremental)
      ) ?? chronological[0];
    return initial?.indexed_at ?? initial?.created_at ?? null;
  }, [activity]);

  return (
    <div className="space-y-6">
      {/* Header & Primary Controls */}
      <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
        <div>
          <h1 className="text-xl font-semibold tracking-tight flex items-center gap-2">
            <Activity className="h-5 w-5 text-accent-violet" />
            Repository Activity & Incremental Sync
          </h1>
          <p className="text-xs text-ink-secondary mt-1 max-w-2xl">
            Compare CogniCode&apos;s indexed commit against GitHub, preview changed files, and re-index only modified code while reusing unchanged embeddings.
          </p>
        </div>

        <div className="flex flex-col items-stretch sm:items-end gap-1.5">
          <div className="flex flex-wrap items-center gap-2">
            <select
              aria-label="Select repository"
              value={selectedRepoId}
              onChange={(e) => setSelectedRepoId(e.target.value)}
              className="rounded-md border border-border-subtle bg-surface-1 px-3 py-1.5 text-xs font-mono text-ink-primary focus:border-accent-violet focus:outline-none focus-visible:ring-2 focus-visible:ring-accent-violet"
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

            <div className="inline-flex items-center gap-1">
              <button
                type="button"
                onClick={handleCheckUpdates}
                disabled={!selectedRepoId || checking}
                title="Check GitHub for new commits and preview changed files. This does not update your indexed repository."
                className="inline-flex items-center gap-1.5 rounded-md border border-border-subtle bg-surface-1 px-3 py-1.5 text-xs font-medium text-ink-primary hover:bg-surface-2 disabled:opacity-50 transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-accent-violet cursor-pointer"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${checking ? "animate-spin" : ""}`} />
                {checking ? "Checking..." : "Check for Updates"}
              </button>
              <InfoTooltip
                label="About Check for Updates"
                align="right"
                text="Check GitHub for new commits and preview changed files. This does not update your indexed repository."
              />
            </div>

            <div className="inline-flex items-center gap-1">
              <button
                type="button"
                onClick={handleSyncNow}
                disabled={!selectedRepoId || syncingTrigger || isSyncActive}
                title="Download and process available changes to update CogniCode's repository index."
                className="inline-flex items-center gap-1.5 rounded-md bg-accent-violet px-3.5 py-1.5 text-xs font-medium text-white hover:bg-accent-violet/90 disabled:opacity-50 transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-accent-violet cursor-pointer"
              >
                <RotateCw className={`h-3.5 w-3.5 ${syncingTrigger || isSyncActive ? "animate-spin" : ""}`} />
                {isSyncActive ? "Syncing..." : syncingTrigger ? "Starting..." : "Sync Now"}
              </button>
              <InfoTooltip
                label="About Sync Now"
                align="right"
                text="Download and process available changes to update CogniCode's repository index."
              />
            </div>
          </div>

          <p className="text-[11px] text-ink-muted">
            <span className="font-medium text-ink-secondary">Check for Updates</span> previews GitHub changes safely ·{" "}
            <span className="font-medium text-ink-secondary">Sync Now</span> updates CogniCode&apos;s index
          </p>
        </div>
      </div>

      {error && (
        <div
          role="alert"
          className="flex items-start gap-2.5 rounded-lg border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-xs text-rose-500"
        >
          <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" />
          <div>
            <div className="font-semibold">Synchronization / GitHub API Error</div>
            <div className="mt-0.5 text-ink-primary">{error}</div>
          </div>
        </div>
      )}

      {(notice || (confirmedUpToDate && !error && !hasUpdates)) && (
        <div
          role="status"
          className="flex items-start gap-2.5 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-4 py-2.5 text-xs text-emerald-500"
        >
          <CheckCircle2 className="h-4 w-4 shrink-0 mt-0.5" />
          <div className="text-ink-primary">
            {notice ??
              "You're up to date! GitHub and CogniCode are using the same commit. No changes need to be synced."}
          </div>
        </div>
      )}

      {activeSync?.status === "FAILED" && activeSync.error_message && (
        <div
          role="alert"
          className="flex items-start gap-2.5 rounded-lg border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-xs text-rose-500"
        >
          <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" />
          <div>
            <div className="font-semibold">
              Latest Synchronization Failed ({shortSha(activeSync.to_commit_sha)})
            </div>
            <div className="mt-0.5 text-ink-primary">{activeSync.error_message}</div>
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
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
            {/* Card 1: Latest GitHub Commit */}
            <div className="rounded-lg border border-border-subtle bg-surface-1 p-4 space-y-2">
              <div className="flex items-center justify-between gap-2 text-[11px] text-ink-muted">
                <span className="inline-flex items-center gap-1 font-medium">
                  Latest GitHub Commit
                  <InfoTooltip
                    label="Latest GitHub Commit explanation"
                    text="Most recent commit available on GitHub."
                  />
                </span>
                {remoteSha && (
                  <span
                    className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${
                      hasUpdates
                        ? "bg-amber-500/15 text-amber-500"
                        : "bg-emerald-500/15 text-emerald-500"
                    }`}
                  >
                    {hasUpdates ? "Update available" : "Up to date"}
                  </span>
                )}
              </div>
              <CommitShaBadge
                sha={remoteSha}
                emptyLabel="Not checked yet"
                accentClass="text-accent-cyan"
              />
              <div className="text-[11px] text-ink-muted">
                Last checked:{" "}
                <span className="text-ink-secondary">
                  {formatDateTime(updateCheck?.checked_at ?? activity.remote_checked_at)}
                </span>
              </div>
            </div>

            {/* Card 2: Latest Indexed Commit */}
            <div className="rounded-lg border border-border-subtle bg-surface-1 p-4 space-y-2">
              <div className="flex items-center justify-between gap-2 text-[11px] text-ink-muted">
                <span className="inline-flex items-center gap-1 font-medium">
                  Latest Indexed Commit
                  <InfoTooltip
                    label="Latest Indexed Commit explanation"
                    text="Most recent commit analysed and stored by CogniCode."
                  />
                </span>
                {indexedSha && (
                  <span className="rounded bg-accent-violet/15 px-1.5 py-0.5 text-[10px] font-medium text-accent-violet">
                    Active
                  </span>
                )}
              </div>
              <CommitShaBadge
                sha={indexedSha}
                emptyLabel="Not yet indexed"
                accentClass="text-accent-violet"
              />
              <div className="text-[11px] text-ink-muted">
                Branch:{" "}
                <span className="font-mono text-ink-secondary">
                  {activity.repository.default_branch}
                </span>
              </div>
            </div>

            {/* Card 3: Last Successful Sync */}
            <div className="rounded-lg border border-border-subtle bg-surface-1 p-4 space-y-2">
              <div className="flex items-center gap-1 text-[11px] text-ink-muted font-medium">
                <span>Last Successful Sync</span>
                <InfoTooltip
                  label="Last Successful Sync explanation"
                  text="When the last incremental synchronization completed successfully."
                />
              </div>
              <div className="text-xs font-semibold text-ink-primary flex items-center gap-1.5">
                <Clock className="h-4 w-4 text-accent-emerald shrink-0" />
                <span>
                  {activity.last_successful_sync_at
                    ? formatDateTime(activity.last_successful_sync_at)
                    : "No incremental sync yet"}
                </span>
              </div>
              <div className="text-[11px] text-ink-muted space-y-0.5">
                <div>
                  Initial Repository Import:{" "}
                  <span className="text-ink-secondary">
                    {formatDateTime(initialImportAt)}
                  </span>
                </div>
              </div>
            </div>

            {/* Card 4: Sync Status & Progress */}
            <div className="rounded-lg border border-border-subtle bg-surface-1 p-4 space-y-2">
              <div className="flex items-center justify-between gap-2 text-[11px] text-ink-muted">
                <span className="inline-flex items-center gap-1 font-medium">
                  Sync Status & Progress
                  <InfoTooltip
                    label="Sync Status and Progress explanation"
                    align="right"
                    text="Current synchronization state and progress."
                  />
                </span>
                {activeSync ? (
                  <SyncStatusBadge status={activeSync.status} />
                ) : (
                  <span className="rounded border border-border-subtle bg-surface-2 px-2 py-0.5 text-[10px] font-medium text-ink-secondary">
                    Idle — no sync in progress
                  </span>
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
              <div className="text-[11px] text-ink-muted flex items-center justify-between gap-2">
                <span>
                  {activeSync
                    ? `Trigger: ${activeSync.trigger_type}`
                    : "No synchronization currently running"}
                </span>
                <span className="font-mono">{activeSync ? `${activeSync.progress_pct}%` : "0%"}</span>
              </div>
            </div>
          </div>

          {/* Live Pending Update Preview when Check for Updates detects new commits */}
          {updateCheck && updateCheck.has_updates && (
            <div className="rounded-lg border border-amber-500/30 bg-amber-500/5 p-4 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <div className="text-sm font-semibold text-amber-500">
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
                  className="inline-flex items-center gap-1.5 rounded-md bg-accent-violet px-3 py-1.5 text-xs font-medium text-white hover:bg-accent-violet/90 disabled:opacity-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-accent-violet cursor-pointer"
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
                          <span title={c.sha} className="font-mono text-accent-cyan mr-2">
                            {shortSha(c.sha)}
                          </span>
                          <span className="text-ink-primary">{c.message ?? "Commit"}</span>
                        </div>
                        <span className="shrink-0 text-[11px] text-ink-muted">
                          {c.author ?? "Unknown"}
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
            {/* Synchronization History */}
            <div className="rounded-lg border border-border-subtle bg-surface-1 p-5 space-y-3">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <div className="flex items-center gap-2 text-sm font-semibold">
                    <History className="h-4 w-4 text-accent-violet" />
                    Synchronization History
                    <InfoTooltip
                      label="About Synchronization History"
                      text="Logs incremental updates triggered manually or by GitHub push webhooks after initial repository import."
                    />
                  </div>
                  <p className="text-[11px] text-ink-muted mt-0.5">
                    Contains incremental synchronization operations after initial import (manual syncs and webhooks).
                  </p>
                </div>
                <span className="text-[11px] text-ink-muted font-medium shrink-0">
                  {syncCountLabel}
                </span>
              </div>

              {activity.sync_history.length === 0 ? (
                <div className="rounded-md border border-border-subtle bg-surface-0 p-4 text-xs text-ink-muted">
                  No incremental syncs yet. Use{" "}
                  <span className="text-ink-primary font-medium">Check for Updates</span> to preview upstream commits or{" "}
                  <span className="text-ink-primary font-medium">Sync Now</span> to apply new changes.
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
                        className={`w-full text-left rounded-md border p-3 transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-accent-violet cursor-pointer space-y-1.5 ${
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
                            <span
                              title={`${ev.from_commit_sha ?? "initial"} → ${ev.to_commit_sha ?? "pending"}`}
                              className="font-mono font-medium text-ink-primary"
                            >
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
                          <div className="text-[11px] text-rose-500 truncate">{ev.error_message}</div>
                        )}

                        <div className="flex flex-wrap items-center justify-between gap-2 text-[10px] text-ink-muted pt-0.5">
                          <span className="font-mono">
                            +{ev.added_files.length} added · ~{ev.modified_files.length} modified · -
                            {ev.deleted_files.length} deleted · {ev.renamed_files.length} renamed
                            {reusedFiles !== null ? ` · ${reusedFiles} files reused` : ""}
                            {reusedEmb !== null ? ` · ${reusedEmb} embeddings reused` : ""}
                          </span>
                          <span>{formatDateTime(ev.completed_at ?? ev.created_at)}</span>
                        </div>
                      </button>
                    );
                  })}
                </div>
              )}
            </div>

            {/* Commit & Version Snapshot History */}
            <div className="rounded-lg border border-border-subtle bg-surface-1 p-5 space-y-3">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <div className="flex items-center gap-2 text-sm font-semibold">
                    <GitCommitHorizontal className="h-4 w-4 text-accent-cyan" />
                    Commit & Version Snapshot History
                    <InfoTooltip
                      label="About Commit and Version Snapshot History"
                      align="right"
                      text="Each snapshot represents a commit-pinned repository index built during initial ingestion or incremental sync."
                    />
                  </div>
                  <p className="text-[11px] text-ink-muted mt-0.5">
                    Each snapshot represents an indexed repository version stored by CogniCode.
                  </p>
                </div>
                <span className="text-[11px] text-ink-muted font-medium shrink-0">
                  {activity.versions.length === 1
                    ? "1 indexed snapshot"
                    : `${activity.versions.length} indexed snapshots`}
                </span>
              </div>

              {activity.versions.length === 0 ? (
                <div className="rounded-md border border-border-subtle bg-surface-0 p-4 text-xs text-ink-muted">
                  No indexed commit versions found yet.
                </div>
              ) : (
                <div className="space-y-2 max-h-96 overflow-y-auto pr-1">
                  {activity.versions.map((ver) => {
                    const isActive = ver.id === activity.repository.active_version_id;
                    return (
                      <div
                        key={ver.id}
                        className="rounded-md border border-border-subtle bg-surface-0 p-3 space-y-2"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex items-center gap-2">
                            <span
                              title={`Full commit SHA: ${ver.commit_sha}`}
                              className="font-mono text-xs font-semibold text-ink-primary"
                            >
                              {shortSha(ver.commit_sha)}
                            </span>
                            {isActive && (
                              <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-medium text-emerald-500">
                                Active
                              </span>
                            )}
                            {Boolean(ver.stats_json?.incremental) && (
                              <span className="rounded bg-accent-violet/15 px-1.5 py-0.5 text-[10px] font-medium text-accent-violet">
                                Incremental
                              </span>
                            )}
                          </div>
                          <StatusBadge status={ver.status} />
                        </div>

                        <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-ink-muted">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span
                              title="Source files indexed in this repository version"
                              className="rounded bg-surface-2 px-1.5 py-0.5 text-ink-secondary"
                            >
                              Files: <span className="font-mono font-medium">{ver.stats_json.files_indexed ?? 0}</span>
                            </span>
                            <span
                              title="Classes, interfaces, functions, and endpoints parsed by Tree-sitter"
                              className="rounded bg-surface-2 px-1.5 py-0.5 text-ink-secondary"
                            >
                              Symbols: <span className="font-mono font-medium">{ver.stats_json.symbols_extracted ?? 0}</span>
                            </span>
                            <span
                              title="AST code chunks indexed for BM25 and vector search"
                              className="rounded bg-surface-2 px-1.5 py-0.5 text-ink-secondary"
                            >
                              Chunks: <span className="font-mono font-medium">{ver.stats_json.chunks_created ?? 0}</span>
                            </span>
                          </div>
                          <span>{formatDateTime(ver.indexed_at ?? ver.created_at)}</span>
                        </div>

                        {ver.error_message && (
                          <div className="text-[11px] text-rose-500">{ver.error_message}</div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          </div>

          {/* Automatic Updates / Webhook Status + Optional Setup Guide */}
          <div className="rounded-lg border border-border-subtle bg-surface-1 p-5 space-y-3 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-4">
              <div className="flex items-start gap-2.5">
                <Webhook className="h-4 w-4 text-accent-violet shrink-0 mt-0.5" />
                <div>
                  <div className="font-semibold text-ink-primary flex items-center gap-1.5">
                    Automatic GitHub Updates (Optional Webhook)
                    <InfoTooltip
                      label="About GitHub Push Webhooks"
                      text="GitHub webhooks automatically notify CogniCode when commits are pushed so your repository stays up to date without manual syncing."
                    />
                  </div>
                  <p className="text-ink-secondary mt-0.5">
                    {settings?.webhook_secret_configured
                      ? "Automatic GitHub push webhooks are enabled and verified with HMAC SHA-256."
                      : "Automatic GitHub updates are not configured. You can still check for updates and synchronize manually."}
                  </p>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-3 shrink-0">
                <span
                  className={`inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-[11px] font-medium ${
                    settings?.webhook_secret_configured
                      ? "border-emerald-500/30 bg-emerald-500/15 text-emerald-500"
                      : "border-border-subtle bg-surface-2 text-ink-secondary"
                  }`}
                >
                  <ShieldCheck className="h-3.5 w-3.5" />
                  {settings?.webhook_secret_configured
                    ? "Webhook Ready"
                    : "Manual Sync Mode"}
                </span>

                <button
                  type="button"
                  onClick={() => setShowWebhookGuide((prev) => !prev)}
                  aria-expanded={showWebhookGuide}
                  className="inline-flex items-center gap-1 rounded-md border border-border-subtle bg-surface-0 px-2.5 py-1 text-[11px] font-medium text-ink-primary hover:bg-surface-2 focus:outline-none focus-visible:ring-2 focus-visible:ring-accent-violet cursor-pointer"
                >
                  {showWebhookGuide ? "Hide Setup Guide" : "Setup Guide"}
                  {showWebhookGuide ? (
                    <ChevronUp className="h-3.5 w-3.5" />
                  ) : (
                    <ChevronDown className="h-3.5 w-3.5" />
                  )}
                </button>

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

            {showWebhookGuide && (
              <div className="rounded-md border border-border-subtle bg-surface-0 p-4 space-y-3 text-xs text-ink-secondary">
                <div className="font-semibold text-ink-primary">
                  Optional: Enable Automatic Push Synchronization
                </div>
                <div className="rounded border border-border-subtle bg-surface-1 px-3 py-2 text-[11px] leading-relaxed">
                  <span className="font-semibold text-ink-primary">Important:</span>{" "}
                  GitHub cannot send webhooks to{" "}
                  <code className="font-mono">localhost</code> or{" "}
                  <code className="font-mono">127.0.0.1</code>. Use a deployed backend&apos;s public HTTPS URL in production, or expose backend port{" "}
                  <code className="font-mono text-ink-primary">8000</code> with a public HTTPS tunnel (such as{" "}
                  <code className="font-mono">ngrok</code> or Cloudflare Tunnel) for local testing.
                </div>
                <ol className="list-decimal list-inside space-y-1.5 leading-relaxed">
                  <li>
                    Configure a secret string in your backend environment file (
                    <code className="rounded bg-surface-2 px-1.5 py-0.5 font-mono text-[11px] text-ink-primary">
                      GITHUB_WEBHOOK_SECRET
                    </code>{" "}
                    in <code className="font-mono text-[11px]">backend/.env</code>) and restart the backend server. CogniCode never exposes this secret in the UI.
                  </li>
                  <li>
                    In GitHub, open your repository&apos;s{" "}
                    <span className="font-medium text-ink-primary">
                      Settings → Webhooks → Add webhook
                    </span>
                    .
                  </li>
                  <li>
                    Set <span className="font-medium text-ink-primary">Payload URL</span> to{" "}
                    {publicWebhookUrl ? (
                      <code className="rounded bg-surface-2 px-1.5 py-0.5 font-mono text-[11px] text-ink-primary break-all">
                        {publicWebhookUrl}
                      </code>
                    ) : (
                      <>
                        your public backend HTTPS URL ending with{" "}
                        <code className="rounded bg-surface-2 px-1.5 py-0.5 font-mono text-[11px] text-ink-primary">
                          /api/v1/webhooks/github
                        </code>{" "}
                        (for example,{" "}
                        <code className="rounded bg-surface-2 px-1.5 py-0.5 font-mono text-[11px] text-ink-secondary">
                          &lt;https-public-tunnel-to-port-8000&gt;/api/v1/webhooks/github
                        </code>{" "}
                        during local testing)
                      </>
                    )}{" "}
                    and <span className="font-medium text-ink-primary">Content type</span> to{" "}
                    <code className="font-mono text-[11px]">application/json</code>.
                  </li>
                  <li>
                    Enter the same secret in GitHub&apos;s{" "}
                    <span className="font-medium text-ink-primary">Secret</span> field. Every delivery is verified on backend endpoint{" "}
                    <code className="font-mono text-[11px]">POST /api/v1/webhooks/github</code> using constant-time{" "}
                    <code className="font-mono text-[11px]">HMAC SHA-256</code> (
                    <code className="font-mono text-[11px]">X-Hub-Signature-256</code>) and deduplicated via{" "}
                    <code className="font-mono text-[11px]">X-GitHub-Delivery</code>.
                  </li>
                  <li>
                    Under <span className="font-medium text-ink-primary">Which events would you like to trigger this webhook?</span>, choose{" "}
                    <span className="font-medium text-ink-primary">Just the push event</span>.
                  </li>
                </ol>
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}
