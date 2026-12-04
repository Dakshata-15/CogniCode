import { useEffect, useState } from "react";
import { NavLink, Outlet } from "react-router-dom";
import {
  Activity,
  BarChart3,
  Code2,
  FolderGit2,
  GitFork,
  GitPullRequest,
  LayoutDashboard,
  MessageSquareCode,
  Moon,
  Network,
  Settings,
  Sun,
  Zap,
} from "lucide-react";
import { apiClient } from "../services/api";
import type { HealthStatus } from "../types/api";
import { useTheme } from "../hooks/useTheme";

interface NavItem {
  to: string;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
  phase?: string;
}

const NAV_ITEMS: NavItem[] = [
  { to: "/", label: "Dashboard", icon: LayoutDashboard },
  { to: "/repositories", label: "Repositories", icon: FolderGit2 },
  { to: "/explorer", label: "Repository Explorer", icon: Code2, phase: "P2" },
  { to: "/chat", label: "AI Code Chat", icon: MessageSquareCode, phase: "P4" },
  { to: "/architecture", label: "Architecture Explorer", icon: Network, phase: "P5" },
  { to: "/impact", label: "Impact Analysis", icon: Zap, phase: "P5" },
  { to: "/activity", label: "Repository Activity", icon: Activity, phase: "P6" },
  { to: "/contributions", label: "Contribution Assistant", icon: GitPullRequest, phase: "P7" },
  { to: "/benchmarks", label: "Benchmark & Evaluation", icon: BarChart3, phase: "P3" },
  { to: "/settings", label: "Settings", icon: Settings },
];

export function MainLayout() {
  const { theme, toggleTheme } = useTheme();
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [apiReachable, setApiReachable] = useState<boolean | null>(null);

  useEffect(() => {
    let active = true;
    apiClient
      .getHealth()
      .then((res) => {
        if (!active) return;
        setHealth(res);
        setApiReachable(true);
      })
      .catch(() => {
        if (!active) return;
        setHealth(null);
        setApiReachable(false);
      });
    return () => {
      active = false;
    };
  }, []);

  return (
    <div className="flex min-h-screen bg-surface-0 text-ink-primary">
      <aside className="w-64 shrink-0 border-r border-border-subtle bg-surface-1 flex flex-col">
        <div className="flex items-center gap-2.5 px-5 py-4 border-b border-border-subtle">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-accent-violet/15 border border-accent-violet/30 text-accent-violet">
            <GitFork className="h-4 w-4" />
          </div>
          <div>
            <div className="text-sm font-semibold tracking-tight">CogniCode</div>
            <div className="text-[11px] text-ink-muted">Repository Intelligence</div>
          </div>
        </div>

        <nav className="flex-1 space-y-0.5 px-3 py-4 overflow-y-auto">
          {NAV_ITEMS.map(({ to, label, icon: Icon, phase }) => (
            <NavLink
              key={to}
              to={to}
              end={to === "/"}
              className={({ isActive }) =>
                `flex items-center justify-between rounded-md px-3 py-2 text-sm transition-colors ${
                  isActive
                    ? "bg-accent-violet/12 text-accent-violet font-medium border border-accent-violet/25"
                    : "text-ink-secondary hover:bg-surface-2 hover:text-ink-primary border border-transparent"
                }`
              }
            >
              <span className="flex items-center gap-2.5 truncate">
                <Icon className="h-4 w-4 shrink-0" />
                <span className="truncate">{label}</span>
              </span>
              {phase && (
                <span className="ml-2 rounded bg-surface-2 px-1.5 py-0.5 text-[10px] font-mono text-ink-muted">
                  {phase}
                </span>
              )}
            </NavLink>
          ))}
        </nav>

        <div className="border-t border-border-subtle p-4 text-xs text-ink-muted space-y-1">
          <div className="font-medium text-ink-secondary">Phase 1 · Foundation</div>
          <div>Understand Code. Connect Logic.</div>
        </div>
      </aside>

      <div className="flex-1 flex flex-col min-w-0">
        <header className="h-14 shrink-0 border-b border-border-subtle bg-surface-1 px-6 flex items-center justify-between">
          <div className="flex items-center gap-3 text-xs">
            <span className="inline-flex items-center gap-1.5 rounded-full border border-border-subtle bg-surface-2 px-2.5 py-1">
              <span
                className={`h-2 w-2 rounded-full ${
                  apiReachable === null
                    ? "bg-slate-400"
                    : apiReachable && health?.status === "ok"
                      ? "bg-accent-emerald"
                      : apiReachable
                        ? "bg-amber-400"
                        : "bg-rose-500"
                }`}
              />
              <span className="font-medium text-ink-secondary">
                {apiReachable === null
                  ? "Checking API..."
                  : !apiReachable
                    ? "Backend Offline"
                    : health?.status === "ok"
                      ? "API + pgvector Ready"
                      : "API Online · DB Degraded"}
              </span>
            </span>
          </div>

          <button
            type="button"
            onClick={toggleTheme}
            className="inline-flex items-center gap-1.5 rounded-md border border-border-subtle bg-surface-2 px-2.5 py-1.5 text-xs font-medium text-ink-secondary hover:text-ink-primary transition-colors cursor-pointer"
            aria-label="Toggle color theme"
          >
            {theme === "dark" ? (
              <>
                <Sun className="h-3.5 w-3.5" />
                Light
              </>
            ) : (
              <>
                <Moon className="h-3.5 w-3.5" />
                Dark
              </>
            )}
          </button>
        </header>

        <main className="flex-1 p-6 overflow-y-auto">
          <div className="mx-auto max-w-6xl">
            <Outlet />
          </div>
        </main>
      </div>
    </div>
  );
}
