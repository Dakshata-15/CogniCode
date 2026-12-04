import { Layers } from "lucide-react";

interface PhasePlaceholderPageProps {
  title: string;
  phase: string;
  description: string;
  plannedCapabilities: string[];
}

export function PhasePlaceholderPage({
  title,
  phase,
  description,
  plannedCapabilities,
}: PhasePlaceholderPageProps) {
  return (
    <div className="space-y-6">
      <div>
        <div className="inline-flex items-center gap-1.5 rounded-md border border-accent-violet/30 bg-accent-violet/10 px-2.5 py-0.5 text-xs font-mono text-accent-violet mb-2">
          Scheduled for {phase}
        </div>
        <h1 className="text-xl font-semibold tracking-tight">{title}</h1>
        <p className="text-sm text-ink-secondary mt-1">{description}</p>
      </div>

      <div className="rounded-lg border border-border-subtle bg-surface-1 p-6 space-y-4">
        <div className="flex items-center gap-2 text-sm font-medium">
          <Layers className="h-4 w-4 text-accent-cyan" />
          Planned Deliverables
        </div>
        <ul className="space-y-2 text-sm text-ink-secondary list-disc list-inside">
          {plannedCapabilities.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
      </div>
    </div>
  );
}
