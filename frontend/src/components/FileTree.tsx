import { useState } from "react";
import { ChevronDown, ChevronRight, FileCode2, Folder, FolderOpen, Star } from "lucide-react";
import type { TreeNode } from "../types/api";

interface FileTreeProps {
  nodes: TreeNode[];
  selectedPath: string | null;
  onSelectFile: (filePath: string) => void;
}

function TreeRow({
  node,
  depth,
  selectedPath,
  onSelectFile,
}: {
  node: TreeNode;
  depth: number;
  selectedPath: string | null;
  onSelectFile: (filePath: string) => void;
}) {
  const [expanded, setExpanded] = useState(depth < 2);
  const isSelected = node.node_type === "file" && node.path === selectedPath;

  if (node.node_type === "dir") {
    return (
      <div>
        <button
          type="button"
          onClick={() => setExpanded((prev) => !prev)}
          style={{ paddingLeft: `${depth * 12 + 8}px` }}
          className="w-full flex items-center gap-1.5 py-1 pr-2 text-left text-xs text-ink-secondary hover:bg-surface-2 hover:text-ink-primary rounded cursor-pointer"
        >
          {expanded ? (
            <ChevronDown className="h-3.5 w-3.5 shrink-0 text-ink-muted" />
          ) : (
            <ChevronRight className="h-3.5 w-3.5 shrink-0 text-ink-muted" />
          )}
          {expanded ? (
            <FolderOpen className="h-3.5 w-3.5 shrink-0 text-accent-cyan" />
          ) : (
            <Folder className="h-3.5 w-3.5 shrink-0 text-accent-cyan" />
          )}
          <span className="truncate font-mono">{node.name}</span>
        </button>
        {expanded &&
          node.children.map((child) => (
            <TreeRow
              key={child.path}
              node={child}
              depth={depth + 1}
              selectedPath={selectedPath}
              onSelectFile={onSelectFile}
            />
          ))}
      </div>
    );
  }

  return (
    <button
      type="button"
      onClick={() => onSelectFile(node.path)}
      style={{ paddingLeft: `${depth * 12 + 24}px` }}
      className={`w-full flex items-center justify-between gap-2 py-1 pr-2 text-left text-xs rounded cursor-pointer transition-colors ${
        isSelected
          ? "bg-accent-violet/15 text-accent-violet font-medium"
          : "text-ink-secondary hover:bg-surface-2 hover:text-ink-primary"
      }`}
    >
      <span className="flex items-center gap-1.5 min-w-0">
        <FileCode2 className="h-3.5 w-3.5 shrink-0 opacity-80" />
        <span className="truncate font-mono">{node.name}</span>
        {node.is_important && <Star className="h-2.5 w-2.5 shrink-0 text-amber-400" />}
      </span>
      {node.symbol_count > 0 && (
        <span className="shrink-0 rounded bg-surface-2 px-1.5 py-0.5 text-[10px] font-mono text-ink-muted">
          {node.symbol_count}
        </span>
      )}
    </button>
  );
}

export function FileTree({ nodes, selectedPath, onSelectFile }: FileTreeProps) {
  return (
    <div className="space-y-0.5">
      {nodes.map((node) => (
        <TreeRow
          key={node.path}
          node={node}
          depth={0}
          selectedPath={selectedPath}
          onSelectFile={onSelectFile}
        />
      ))}
    </div>
  );
}
