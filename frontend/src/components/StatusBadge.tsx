import type { VersionStatus } from "../types/api";

const STATUS_STYLES: Record<VersionStatus, string> = {
  QUEUED: "bg-slate-500/15 text-slate-300 border-slate-500/30",
  CLONING: "bg-cyan-500/15 text-cyan-400 border-cyan-500/30",
  PARSING: "bg-violet-500/15 text-violet-400 border-violet-500/30",
  EMBEDDING: "bg-violet-500/15 text-violet-300 border-violet-500/30",
  READY: "bg-emerald-500/15 text-emerald-400 border-emerald-500/30",
  FAILED: "bg-rose-500/15 text-rose-400 border-rose-500/30",
};

interface StatusBadgeProps {
  status: VersionStatus;
}

export function StatusBadge({ status }: StatusBadgeProps) {
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 text-xs font-medium tracking-wide ${STATUS_STYLES[status]}`}
    >
      <span className="h-1.5 w-1.5 rounded-full bg-current" />
      {status}
    </span>
  );
}
