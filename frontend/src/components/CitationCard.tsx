import { useState } from "react";
import { Link } from "react-router-dom";
import { ChevronDown, ChevronRight, ExternalLink, FileCode2 } from "lucide-react";
import type { Citation } from "../types/api";

interface CitationCardProps {
  repositoryId: string;
  citation: Citation;
  index: number;
}

export function CitationCard({ repositoryId, citation, index }: CitationCardProps) {
  const [expanded, setExpanded] = useState(index === 0);
  const explorerUrl = `/explorer?repo=${encodeURIComponent(repositoryId)}&file=${encodeURIComponent(
    citation.file_path
  )}&line=${citation.start_line}`;

  return (
    <div className="rounded-md border border-border-subtle bg-surface-0 overflow-hidden text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 bg-surface-1/60">
        <button
          type="button"
          onClick={() => setExpanded((prev) => !prev)}
          className="flex items-center gap-1.5 text-left min-w-0 cursor-pointer hover:text-accent-cyan"
        >
          {expanded ? (
            <ChevronDown className="h-3.5 w-3.5 shrink-0 text-ink-muted" />
          ) : (
            <ChevronRight className="h-3.5 w-3.5 shrink-0 text-ink-muted" />
          )}
          <FileCode2 className="h-3.5 w-3.5 shrink-0 text-accent-cyan" />
          <span className="font-mono font-medium truncate">{citation.file_path}</span>
          <span className="rounded bg-surface-2 px-1.5 py-0.5 text-[10px] font-mono text-ink-secondary shrink-0">
            L{citation.start_line}–L{citation.end_line}
          </span>
        </button>

        <div className="flex items-center gap-2 shrink-0">
          <span className="rounded bg-surface-2 px-1.5 py-0.5 text-[10px] font-mono text-ink-muted">
            {citation.claim_type}
          </span>
          <Link
            to={explorerUrl}
            className="inline-flex items-center gap-1 text-[11px] text-accent-cyan hover:underline"
          >
            Open source
            <ExternalLink className="h-3 w-3" />
          </Link>
        </div>
      </div>

      {expanded && (
        <div className="p-3 space-y-2 border-t border-border-subtle">
          <div className="text-ink-secondary">
            <span className="font-medium text-ink-primary">Support: </span>
            {citation.explanation}
          </div>
          <pre className="overflow-x-auto rounded border border-border-subtle bg-surface-1 p-2.5 text-[11px] font-mono text-ink-primary whitespace-pre">
            {citation.quoted_snippet}
          </pre>
        </div>
      )}
    </div>
  );
}
