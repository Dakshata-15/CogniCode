import { AlertTriangle, CheckCircle2, HelpCircle } from "lucide-react";
import type { EvidenceStatus } from "../types/api";

const EVIDENCE_STYLES: Record<
  EvidenceStatus,
  { label: string; classes: string; icon: React.ComponentType<{ className?: string }> }
> = {
  VERIFIED: {
    label: "VERIFIED",
    classes: "bg-emerald-500/15 text-emerald-400 border-emerald-500/30",
    icon: CheckCircle2,
  },
  PARTIALLY_VERIFIED: {
    label: "PARTIALLY VERIFIED",
    classes: "bg-amber-500/15 text-amber-300 border-amber-500/30",
    icon: AlertTriangle,
  },
  INSUFFICIENT_EVIDENCE: {
    label: "INSUFFICIENT EVIDENCE",
    classes: "bg-rose-500/15 text-rose-300 border-rose-500/30",
    icon: HelpCircle,
  },
};

export function EvidenceBadge({ status }: { status: EvidenceStatus }) {
  const meta = EVIDENCE_STYLES[status];
  const Icon = meta.icon;
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 text-[11px] font-mono font-medium ${meta.classes}`}
    >
      <Icon className="h-3 w-3" />
      {meta.label}
    </span>
  );
}
