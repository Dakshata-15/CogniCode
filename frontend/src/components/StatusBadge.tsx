import type { VersionStatus } from "../types/api";

const STATUS_META: Record<VersionStatus, { label: string; classes: string }> = {
  QUEUED: {
    label: "Pending",
    classes: "bg-slate-500/15 text-slate-300 border-slate-500/30",
  },
  CLONING: {
    label: "Cloning",
    classes: "bg-cyan-500/15 text-cyan-400 border-cyan-500/30",
  },
  DISCOVERING_FILES: {
    label: "Discovering files",
    classes: "bg-cyan-500/15 text-cyan-300 border-cyan-500/30",
  },
  PARSING: {
    label: "Parsing",
    classes: "bg-violet-500/15 text-violet-400 border-violet-500/30",
  },
  INDEXING: {
    label: "Indexing",
    classes: "bg-violet-500/15 text-violet-300 border-violet-500/30",
  },
  EMBEDDING: {
    label: "Embedding",
    classes: "bg-violet-500/15 text-violet-300 border-violet-500/30",
  },
  COMPLETED: {
    label: "Completed",
    classes: "bg-emerald-500/15 text-emerald-400 border-emerald-500/30",
  },
  READY: {
    label: "Ready",
    classes: "bg-emerald-500/15 text-emerald-400 border-emerald-500/30",
  },
  FAILED: {
    label: "Failed",
    classes: "bg-rose-500/15 text-rose-400 border-rose-500/30",
  },
};

export function isIngestionActive(status: VersionStatus | undefined): boolean {
  return (
    status === "QUEUED" ||
    status === "CLONING" ||
    status === "DISCOVERING_FILES" ||
    status === "PARSING" ||
    status === "INDEXING" ||
    status === "EMBEDDING"
  );
}

export function StatusBadge({ status }: { status: VersionStatus }) {
  const meta = STATUS_META[status];
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 text-xs font-medium tracking-wide ${meta.classes}`}
    >
      <span
        className={`h-1.5 w-1.5 rounded-full bg-current ${
          isIngestionActive(status) ? "animate-pulse" : ""
        }`}
      />
      {meta.label}
    </span>
  );
}
