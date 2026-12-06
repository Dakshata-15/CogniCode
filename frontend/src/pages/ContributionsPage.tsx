import { FormEvent, useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import {
  AlertCircle,
  CheckCircle2,
  Code2,
  ExternalLink,
  FileDiff,
  FlaskConical,
  GitBranch,
  GitCommitHorizontal,
  GitPullRequest,
  Play,
  RefreshCw,
  Search,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Terminal,
  ThumbsDown,
  ThumbsUp,
  XCircle,
} from "lucide-react";
import { apiClient } from "../services/api";
import type {
  ContributionDetailResponse,
  ContributionSession,
  GithubActionProposal,
  MCPCapabilitiesResponse,
  ProposalActionType,
  ProposalStatus,
  Repository,
  TestExecutionPreviewResponse,
  TestRunStatus,
} from "../types/api";

const TEST_STATUS_META: Record<TestRunStatus, { label: string; classes: string }> = {
  PASSED: {
    label: "PASSED",
    classes: "bg-emerald-500/15 text-emerald-500",
  },
  TESTS_FAILED: {
    label: "TESTS FAILED",
    classes: "bg-rose-500/15 text-rose-500",
  },
  ENVIRONMENT_ERROR: {
    label: "ENVIRONMENT ERROR",
    classes: "bg-orange-500/15 text-orange-400",
  },
  NO_TESTS_COLLECTED: {
    label: "NO TESTS COLLECTED",
    classes: "bg-amber-500/15 text-amber-500",
  },
  CONFIGURATION_ERROR: {
    label: "CONFIGURATION ERROR",
    classes: "bg-amber-500/15 text-amber-500",
  },
  EXECUTION_ERROR: {
    label: "EXECUTION ERROR",
    classes: "bg-rose-500/15 text-rose-500",
  },
  TIMEOUT: {
    label: "TIMEOUT",
    classes: "bg-rose-500/15 text-rose-500",
  },
};

const PROPOSAL_STATUS_META: Record<ProposalStatus, { label: string; classes: string }> = {
  PENDING_APPROVAL: {
    label: "Awaiting Approval",
    classes: "bg-amber-500/15 text-amber-500 border-amber-500/30",
  },
  APPROVED: {
    label: "Approved (Ready to Execute)",
    classes: "bg-cyan-500/15 text-cyan-500 border-cyan-500/30",
  },
  REJECTED: {
    label: "Rejected",
    classes: "bg-rose-500/15 text-rose-500 border-rose-500/30",
  },
  EXECUTED: {
    label: "Executed",
    classes: "bg-emerald-500/15 text-emerald-500 border-emerald-500/30",
  },
  FAILED: {
    label: "Failed",
    classes: "bg-rose-500/15 text-rose-500 border-rose-500/30",
  },
};

const ALL_PROPOSAL_ACTIONS: Array<{
  type: ProposalActionType;
  label: string;
  description: string;
}> = [
  { type: "CREATE_BRANCH", label: "Create Git Branch", description: "Create feature branch on GitHub via MCP" },
  { type: "APPLY_PATCH", label: "Validate & Apply Patch", description: "Revalidate diffs against active snapshot" },
  { type: "CREATE_COMMIT", label: "Create Commit", description: "Push validated files to feature branch via MCP" },
  { type: "CREATE_PR", label: "Create Pull Request", description: "Open pull request on GitHub via MCP" },
];

function UnifiedDiffViewer({ diffText }: { diffText: string }) {
  if (!diffText.trim()) {
    return (
      <div className="rounded border border-border-subtle bg-surface-0 p-3 text-xs text-ink-muted">
        No textual line changes detected.
      </div>
    );
  }
  return (
    <pre className="max-h-80 overflow-auto rounded-md border border-border-subtle bg-surface-0 p-3 text-[11px] font-mono leading-relaxed">
      {diffText.split("\n").map((line, idx) => {
        let color = "text-ink-secondary";
        if (line.startsWith("+++") || line.startsWith("---")) {
          color = "text-ink-muted font-semibold";
        } else if (line.startsWith("@@")) {
          color = "text-accent-cyan";
        } else if (line.startsWith("+")) {
          color = "text-emerald-500 bg-emerald-500/10 block";
        } else if (line.startsWith("-")) {
          color = "text-rose-500 bg-rose-500/10 block";
        }
        return (
          <span key={idx} className={color}>
            {line}
            {"\n"}
          </span>
        );
      })}
    </pre>
  );
}

export function ContributionsPage() {
  const [searchParams] = useSearchParams();
  const [repos, setRepos] = useState<Repository[]>([]);
  const [selectedRepoId, setSelectedRepoId] = useState("");
  const [capabilities, setCapabilities] = useState<MCPCapabilitiesResponse | null>(null);
  const [history, setHistory] = useState<ContributionSession[]>([]);
  const [detail, setDetail] = useState<ContributionDetailResponse | null>(null);

  const [issueRef, setIssueRef] = useState("");
  const [patchGuidance, setPatchGuidance] = useState("");
  const [selectedDiffIdx, setSelectedDiffIdx] = useState(0);

  const [runnerProfile, setRunnerProfile] = useState("maven_test");
  const [testPreview, setTestPreview] = useState<TestExecutionPreviewResponse | null>(null);
  const [targetTestPaths, setTargetTestPaths] = useState("");
  const [applyPatchInTests, setApplyPatchInTests] = useState(true);
  const [draftPr, setDraftPr] = useState(true);
  const [selectedActions, setSelectedActions] = useState<ProposalActionType[]>([
    "CREATE_BRANCH",
    "APPLY_PATCH",
    "CREATE_COMMIT",
    "CREATE_PR",
  ]);

  const [busyStep, setBusyStep] = useState<string | null>(null);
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

    apiClient
      .getMcpCapabilities()
      .then(setCapabilities)
      .catch(() =>
        setCapabilities({
          connected: false,
          mode: "builtin",
          server_name: null,
          available_tools: [],
          supported_workflow_tools: [],
          missing_tools: [],
          write_enabled: false,
          error: "Unable to query MCP capabilities.",
        })
      );
  }, [searchParams]);

  async function refreshHistory(repoId: string) {
    if (!repoId) return;
    try {
      const items = await apiClient.listContributions(repoId);
      setHistory(items);
    } catch {
      setHistory([]);
    }
  }

  useEffect(() => {
    setDetail(null);
    setError(null);
    setNotice(null);
    setTargetTestPaths("");
    if (selectedRepoId) {
      refreshHistory(selectedRepoId);
      apiClient
        .previewContributionTests(selectedRepoId)
        .then((preview) => {
          setTestPreview(preview);
          setRunnerProfile(preview.recommended_profile);
        })
        .catch(() => setTestPreview(null));
    } else {
      setHistory([]);
      setTestPreview(null);
    }
  }, [selectedRepoId]);

  const selectedProfileInfo = useMemo(() => {
    if (!testPreview) return null;
    return (
      testPreview.available_profiles.find((p) => p.profile === runnerProfile) ?? null
    );
  }, [testPreview, runnerProfile]);

  const plannedTestCommand = useMemo(() => {
    if (!selectedProfileInfo) return "";
    if (selectedProfileInfo.supports_paths && targetTestPaths.trim()) {
      const suffix = targetTestPaths
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean)
        .join(" ");
      return `${selectedProfileInfo.planned_command} ${suffix}`;
    }
    return selectedProfileInfo.planned_command;
  }, [selectedProfileInfo, targetTestPaths]);

  const selectedRepo = useMemo(
    () => repos.find((r) => r.id === selectedRepoId) ?? null,
    [repos, selectedRepoId]
  );

  async function handleAnalyzeIssue(e: FormEvent) {
    e.preventDefault();
    if (!selectedRepoId || !issueRef.trim()) return;
    setBusyStep("issue");
    setError(null);
    setNotice(null);
    try {
      const res = await apiClient.analyzeIssue(selectedRepoId, issueRef.trim());
      setDetail(res);
      setSelectedDiffIdx(0);
      setNotice(`Fetched and analyzed Issue #${res.contribution.issue_number}.`);
      await refreshHistory(selectedRepoId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to fetch or analyze GitHub issue.");
    } finally {
      setBusyStep(null);
    }
  }

  async function handleSelectHistory(contribId: string) {
    if (!selectedRepoId || !contribId) return;
    setBusyStep("load");
    setError(null);
    try {
      const res = await apiClient.getContributionDetail(selectedRepoId, contribId);
      setDetail(res);
      setSelectedDiffIdx(0);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load contribution session.");
    } finally {
      setBusyStep(null);
    }
  }

  async function handleInvestigate() {
    if (!selectedRepoId || !detail) return;
    setBusyStep("investigate");
    setError(null);
    setNotice(null);
    try {
      const res = await apiClient.investigateContribution(selectedRepoId, detail.contribution.id);
      setDetail(res);
      setNotice("Repository code investigation and citation verification completed.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Codebase investigation failed.");
    } finally {
      setBusyStep(null);
    }
  }

  async function handleGeneratePatch() {
    if (!selectedRepoId || !detail) return;
    setBusyStep("patch");
    setError(null);
    setNotice(null);
    try {
      const res = await apiClient.generateContributionPatch(
        selectedRepoId,
        detail.contribution.id,
        patchGuidance.trim() || undefined
      );
      setDetail(res);
      setSelectedDiffIdx(0);
      setNotice("Generated validated file-by-file patch proposal. Review diffs carefully before approving actions.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to generate code patch.");
    } finally {
      setBusyStep(null);
    }
  }

  async function handleRejectPatch() {
    if (!selectedRepoId || !detail) return;
    setBusyStep("reject_patch");
    setError(null);
    try {
      const res = await apiClient.rejectContributionPatch(selectedRepoId, detail.contribution.id);
      setDetail(res);
      setNotice("Proposed code patch marked as rejected.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to reject patch.");
    } finally {
      setBusyStep(null);
    }
  }

  async function handleRunTests() {
    if (!selectedRepoId || !detail) return;
    if (selectedProfileInfo && !selectedProfileInfo.compatible) {
      setError(
        selectedProfileInfo.reason ||
          `Selected profile '${runnerProfile}' is incompatible with ${testPreview?.detected_project_type ?? "this repository"}.`
      );
      return;
    }
    setBusyStep("tests");
    setError(null);
    setNotice(null);
    try {
      const paths =
        selectedProfileInfo?.supports_paths
          ? targetTestPaths
              .split(",")
              .map((s) => s.trim())
              .filter(Boolean)
          : [];
      const res = await apiClient.runContributionTests(selectedRepoId, detail.contribution.id, {
        runner_profile: runnerProfile,
        target_test_paths: paths,
        apply_patch: applyPatchInTests,
      });
      setDetail(res);
      const latestRun = res.contribution.test_results_json?.execution_runs?.[0];
      if (latestRun) {
        setNotice(
          `Test run finished with status ${latestRun.status} (${latestRun.command}).`
        );
      } else {
        setNotice("Controlled sandbox test run completed.");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Test execution failed.");
    } finally {
      setBusyStep(null);
    }
  }

  async function handleCreateProposals() {
    if (!selectedRepoId || !detail || selectedActions.length === 0) return;
    setBusyStep("propose");
    setError(null);
    setNotice(null);
    try {
      const res = await apiClient.createContributionProposals(
        selectedRepoId,
        detail.contribution.id,
        selectedActions,
        draftPr
      );
      setDetail(res);
      setNotice("Created GitHub action proposals awaiting your explicit approval.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create action proposals.");
    } finally {
      setBusyStep(null);
    }
  }

  async function handleProposalAction(
    prop: GithubActionProposal,
    op: "approve" | "reject" | "execute"
  ) {
    if (!selectedRepoId || !detail) return;
    setBusyStep(`prop:${prop.id}`);
    setError(null);
    setNotice(null);
    try {
      if (op === "approve") {
        await apiClient.approveProposal(selectedRepoId, prop.id);
        setNotice(`Approved action: ${prop.title}`);
      } else if (op === "reject") {
        await apiClient.rejectProposal(selectedRepoId, prop.id, "Rejected by reviewer in UI.");
        setNotice(`Rejected action: ${prop.title}`);
      } else {
        const execRes = await apiClient.executeProposal(selectedRepoId, prop.id);
        if (execRes.log.status === "SUCCESS") {
          setNotice(`Executed ${prop.action_type} via MCP (${execRes.log.mcp_tool_name}).`);
        } else {
          setError(execRes.log.error_message || "MCP execution failed.");
        }
      }
      const updated = await apiClient.getContributionDetail(selectedRepoId, detail.contribution.id);
      setDetail(updated);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Proposal operation failed.");
    } finally {
      setBusyStep(null);
    }
  }

  const contrib = detail?.contribution ?? null;
  const issueData = contrib?.issue_data_json ?? {};
  const issueAnalysis = contrib?.issue_analysis_json ?? {};
  const investigation = contrib?.investigation_json ?? {};
  const solution = contrib?.solution_json ?? {};
  const patch = contrib?.patch_json ?? {};
  const patchFiles = patch.files ?? [];
  const activePatchFile = patchFiles[selectedDiffIdx] ?? patchFiles[0] ?? null;
  const testResults = contrib?.test_results_json ?? {};
  const executedRuns = testResults.execution_runs ?? [];

  return (
    <div className="space-y-6">
      {/* Header + MCP Readiness */}
      <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
        <div>
          <h1 className="text-xl font-semibold tracking-tight flex items-center gap-2">
            <GitPullRequest className="h-5 w-5 text-accent-violet" />
            Contribution Assistant (GitHub MCP)
          </h1>
          <p className="text-xs text-ink-secondary mt-1 max-w-2xl">
            Analyze GitHub issues, investigate verified repository code, preview file-by-file patches, run sandboxed tests, and approve external GitHub actions safely.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <span
            className={`inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-[11px] font-medium ${
              capabilities?.connected
                ? "border-emerald-500/30 bg-emerald-500/15 text-emerald-500"
                : "border-rose-500/30 bg-rose-500/15 text-rose-500"
            }`}
          >
            <ShieldCheck className="h-3.5 w-3.5" />
            {capabilities
              ? capabilities.connected
                ? `MCP Ready (${capabilities.mode} · ${capabilities.supported_workflow_tools.length} tools)`
                : "MCP Unavailable"
              : "Checking MCP..."}
          </span>

          <span
            className={`inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-[11px] font-medium ${
              capabilities?.write_enabled
                ? "border-cyan-500/30 bg-cyan-500/15 text-cyan-500"
                : "border-border-subtle bg-surface-1 text-ink-secondary"
            }`}
          >
            {capabilities?.write_enabled ? "Write Token Ready" : "Read-Only (No GITHUB_TOKEN)"}
          </span>
        </div>
      </div>

      {/* Repository + Issue Input Form */}
      <form
        onSubmit={handleAnalyzeIssue}
        className="rounded-lg border border-border-subtle bg-surface-1 p-5 space-y-4"
      >
        <div className="grid grid-cols-1 gap-3 md:grid-cols-12">
          <div className="md:col-span-4">
            <label htmlFor="contrib-repo" className="block text-xs text-ink-secondary mb-1.5">
              Target Repository
            </label>
            <select
              id="contrib-repo"
              value={selectedRepoId}
              onChange={(e) => setSelectedRepoId(e.target.value)}
              className="w-full rounded-md border border-border-subtle bg-surface-0 px-3 py-2 text-xs font-mono text-ink-primary focus:border-accent-violet focus:outline-none"
            >
              {repos.length === 0 ? (
                <option value="">No repositories imported</option>
              ) : (
                repos.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.owner}/{r.name} ({r.default_branch})
                  </option>
                ))
              )}
            </select>
          </div>

          <div className="md:col-span-5">
            <label htmlFor="issue-ref" className="block text-xs text-ink-secondary mb-1.5">
              GitHub Issue URL or Number
            </label>
            <input
              id="issue-ref"
              type="text"
              required
              value={issueRef}
              onChange={(e) => setIssueRef(e.target.value)}
              placeholder={
                selectedRepo
                  ? `https://github.com/${selectedRepo.owner}/${selectedRepo.name}/issues/1 or #1`
                  : "Issue number (e.g. 42) or GitHub issue URL"
              }
              className="w-full rounded-md border border-border-subtle bg-surface-0 px-3 py-2 text-xs font-mono placeholder:text-ink-muted focus:border-accent-violet focus:outline-none"
            />
          </div>

          <div className="md:col-span-3 flex items-end">
            <button
              type="submit"
              disabled={!selectedRepoId || busyStep !== null}
              className="w-full inline-flex items-center justify-center gap-1.5 rounded-md bg-accent-violet px-4 py-2 text-xs font-medium text-white hover:bg-accent-violet/90 disabled:opacity-50 cursor-pointer"
            >
              <Search className={`h-3.5 w-3.5 ${busyStep === "issue" ? "animate-spin" : ""}`} />
              {busyStep === "issue" ? "Analyzing Issue..." : "Fetch & Analyze Issue"}
            </button>
          </div>
        </div>

        {history.length > 0 && (
          <div className="flex flex-wrap items-center gap-2 pt-1 text-xs">
            <span className="text-ink-muted">Recent sessions:</span>
            {history.slice(0, 6).map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => handleSelectHistory(item.id)}
                className={`rounded-md border px-2 py-1 font-mono text-[11px] transition-colors cursor-pointer ${
                  contrib?.id === item.id
                    ? "border-accent-violet bg-accent-violet/15 text-accent-violet"
                    : "border-border-subtle bg-surface-0 text-ink-secondary hover:text-ink-primary"
                }`}
              >
                #{item.issue_number} · {item.issue_title.slice(0, 28)}
              </button>
            ))}
          </div>
        )}
      </form>

      {error && (
        <div
          role="alert"
          className="flex items-start gap-2.5 rounded-lg border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-xs text-rose-500"
        >
          <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" />
          <div className="text-ink-primary">{error}</div>
        </div>
      )}

      {notice && (
        <div
          role="status"
          className="flex items-start gap-2.5 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-4 py-2.5 text-xs text-emerald-500"
        >
          <CheckCircle2 className="h-4 w-4 shrink-0 mt-0.5" />
          <div className="text-ink-primary">{notice}</div>
        </div>
      )}

      {!contrib ? (
        <div className="rounded-lg border border-border-subtle bg-surface-1 p-8 text-center text-xs text-ink-muted">
          Enter a GitHub issue number or URL above (or select a saved session) to start an evidence-based contribution workflow.
        </div>
      ) : (
        <div className="space-y-6">
          {/* 1. Issue Details & AI Analysis */}
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            <div className="rounded-lg border border-border-subtle bg-surface-1 p-5 space-y-3">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <div className="flex items-center gap-2 text-xs text-ink-muted">
                    <span className="font-mono font-semibold text-accent-cyan">
                      #{contrib.issue_number}
                    </span>
                    <span className="rounded bg-surface-2 px-1.5 py-0.5 text-[10px] uppercase">
                      {issueData.state ?? "open"}
                    </span>
                    <span>by {issueData.author ?? "unknown"}</span>
                  </div>
                  <h2 className="text-sm font-semibold mt-1">{contrib.issue_title}</h2>
                </div>
                <a
                  href={contrib.issue_url}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1 text-xs text-accent-cyan hover:underline shrink-0"
                >
                  Open on GitHub
                  <ExternalLink className="h-3.5 w-3.5" />
                </a>
              </div>

              {(issueData.labels ?? []).length > 0 && (
                <div className="flex flex-wrap gap-1.5">
                  {(issueData.labels ?? []).map((lbl) => (
                    <span
                      key={lbl}
                      className="rounded-full border border-border-subtle bg-surface-2 px-2 py-0.5 text-[10px] font-mono text-ink-secondary"
                    >
                      {lbl}
                    </span>
                  ))}
                </div>
              )}

              <div className="max-h-52 overflow-y-auto rounded-md border border-border-subtle bg-surface-0 p-3 text-xs text-ink-secondary whitespace-pre-wrap">
                {issueData.body?.trim() || "(No issue description body provided.)"}
              </div>
              <div className="text-[11px] text-ink-muted">
                Comments retrieved via MCP: {(issueData.comments ?? []).length}
              </div>
            </div>

            <div className="rounded-lg border border-border-subtle bg-surface-1 p-5 space-y-3 text-xs">
              <div className="flex items-center justify-between gap-2">
                <div className="font-semibold text-sm flex items-center gap-1.5">
                  <Sparkles className="h-4 w-4 text-accent-violet" />
                  Issue Analysis
                </div>
                <span className="rounded bg-surface-2 px-2 py-0.5 font-mono text-[10px] text-ink-muted">
                  {issueAnalysis.analysis_mode ?? "analyzed"}
                </span>
              </div>

              <div className="rounded-md border border-border-subtle bg-surface-0 p-3">
                <div className="font-medium text-ink-primary mb-1">Summary</div>
                <p className="text-ink-secondary leading-relaxed">
                  {issueAnalysis.problem_summary || "No summary generated."}
                </p>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div className="rounded-md border border-border-subtle bg-surface-0 p-3">
                  <div className="font-medium text-ink-primary mb-1">Expected Behavior</div>
                  <p className="text-ink-secondary">
                    {issueAnalysis.expected_behavior || "Not explicitly specified in issue."}
                  </p>
                </div>
                <div className="rounded-md border border-border-subtle bg-surface-0 p-3">
                  <div className="font-medium text-ink-primary mb-1">Actual Behavior</div>
                  <p className="text-ink-secondary">
                    {issueAnalysis.actual_behavior || "Not explicitly specified in issue."}
                  </p>
                </div>
              </div>

              {(issueAnalysis.missing_information_and_ambiguities ?? []).length > 0 && (
                <div className="rounded-md border border-amber-500/30 bg-amber-500/5 p-3">
                  <div className="font-medium text-amber-500 mb-1">
                    Missing Information & Ambiguities
                  </div>
                  <ul className="list-disc list-inside space-y-0.5 text-ink-secondary">
                    {(issueAnalysis.missing_information_and_ambiguities ?? []).map((item, i) => (
                      <li key={i}>{item}</li>
                    ))}
                  </ul>
                </div>
              )}

              <div className="flex justify-end pt-1">
                <button
                  type="button"
                  onClick={handleInvestigate}
                  disabled={busyStep !== null}
                  className="inline-flex items-center gap-1.5 rounded-md bg-accent-violet px-3.5 py-2 text-xs font-medium text-white hover:bg-accent-violet/90 disabled:opacity-50 cursor-pointer"
                >
                  <Code2 className={`h-3.5 w-3.5 ${busyStep === "investigate" ? "animate-spin" : ""}`} />
                  {busyStep === "investigate"
                    ? "Investigating Repository..."
                    : "Investigate Codebase & Root Cause"}
                </button>
              </div>
            </div>
          </div>

          {/* 2. Code Investigation + Root Cause + Proposed Solution */}
          {Object.keys(investigation).length > 0 && (
            <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
              <div className="rounded-lg border border-border-subtle bg-surface-1 p-5 space-y-4 text-xs">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold">
                    Repository Investigation & Root Cause
                  </h3>
                  <div className="flex items-center gap-2">
                    <span className="rounded bg-surface-2 px-2 py-0.5 font-mono text-[10px] text-ink-secondary">
                      {investigation.evidence_status ?? "PENDING"}
                    </span>
                    <span className="rounded bg-accent-violet/15 px-2 py-0.5 font-mono text-[10px] text-accent-violet">
                      Confidence: {investigation.confidence ?? "LOW"}
                    </span>
                  </div>
                </div>

                {investigation.insufficient_evidence && (
                  <div className="rounded-md border border-amber-500/30 bg-amber-500/10 p-3 text-ink-primary">
                    <span className="font-semibold text-amber-500">Insufficient Evidence: </span>
                    {investigation.insufficient_evidence_reason ||
                      "Retrieved repository evidence was insufficient to confirm root cause."}
                  </div>
                )}

                <div className="rounded-md border border-border-subtle bg-surface-0 p-3 space-y-1">
                  <div className="font-semibold text-ink-primary">Likely Root Cause</div>
                  <p className="text-ink-secondary leading-relaxed">
                    {investigation.root_cause || "No root cause determined."}
                  </p>
                </div>

                {investigation.code_flow && (
                  <div className="rounded-md border border-border-subtle bg-surface-0 p-3 space-y-1">
                    <div className="font-semibold text-ink-primary">Observed Code Flow</div>
                    <p className="text-ink-secondary leading-relaxed">{investigation.code_flow}</p>
                  </div>
                )}

                <div className="space-y-2">
                  <div className="font-semibold text-ink-primary">
                    Relevant Files & Verified Citations ({(investigation.verified_citations ?? []).length})
                  </div>
                  {(investigation.relevant_files ?? []).map((rf) => (
                    <div
                      key={rf.file_path}
                      className="rounded-md border border-border-subtle bg-surface-0 p-2.5 space-y-1"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono font-medium text-accent-cyan truncate">
                          {rf.file_path}
                        </span>
                        <Link
                          to={`/explorer?repo=${encodeURIComponent(selectedRepoId)}&file=${encodeURIComponent(rf.file_path)}`}
                          className="text-[11px] text-accent-violet hover:underline shrink-0"
                        >
                          Open file
                        </Link>
                      </div>
                      <p className="text-ink-secondary">{rf.relevance_reason}</p>
                    </div>
                  ))}

                  {(investigation.verified_citations ?? []).slice(0, 6).map((cit, idx) => (
                    <div
                      key={`${cit.file_path}:${cit.start_line}:${idx}`}
                      className="rounded-md border border-emerald-500/25 bg-emerald-500/5 p-2.5 space-y-1"
                    >
                      <div className="flex items-center justify-between gap-2 font-mono text-[11px]">
                        <span className="text-emerald-500">
                          {cit.file_path} (L{cit.start_line}–L{cit.end_line})
                        </span>
                        <Link
                          to={`/explorer?repo=${encodeURIComponent(selectedRepoId)}&file=${encodeURIComponent(cit.file_path)}&line=${cit.start_line}`}
                          className="font-sans text-accent-cyan hover:underline"
                        >
                          View lines
                        </Link>
                      </div>
                      <pre className="overflow-x-auto text-[11px] font-mono text-ink-secondary">
                        {cit.quoted_snippet}
                      </pre>
                    </div>
                  ))}
                </div>
              </div>

              <div className="rounded-lg border border-border-subtle bg-surface-1 p-5 space-y-4 text-xs">
                <div className="flex items-center justify-between">
                  <h3 className="text-sm font-semibold">Proposed Solution & Risks</h3>
                  <span className="rounded bg-surface-2 px-2 py-0.5 font-mono text-[10px] text-ink-muted">
                    {solution.generation_mode ?? "solution"}
                  </span>
                </div>

                <div className="rounded-md border border-border-subtle bg-surface-0 p-3 space-y-1">
                  <div className="font-semibold text-ink-primary">Implementation Approach</div>
                  <p className="text-ink-secondary whitespace-pre-wrap leading-relaxed">
                    {solution.implementation_approach || "No implementation approach yet."}
                  </p>
                </div>

                {(solution.files_to_change ?? []).length > 0 && (
                  <div className="space-y-1.5">
                    <div className="font-semibold text-ink-primary">Files Likely to Change</div>
                    {(solution.files_to_change ?? []).map((f) => (
                      <div
                        key={f.file_path}
                        className="rounded border border-border-subtle bg-surface-0 px-3 py-2"
                      >
                        <div className="font-mono text-ink-primary">{f.file_path}</div>
                        <div className="text-ink-secondary mt-0.5">{f.change_summary}</div>
                      </div>
                    ))}
                  </div>
                )}

                {(solution.risks_and_affected_components ?? []).length > 0 && (
                  <div className="rounded-md border border-border-subtle bg-surface-0 p-3 space-y-1">
                    <div className="font-semibold text-ink-primary">
                      Potential Side Effects & Impacted Components
                    </div>
                    <ul className="list-disc list-inside space-y-0.5 text-ink-secondary">
                      {(solution.risks_and_affected_components ?? []).map((r, i) => (
                        <li key={i}>{r}</li>
                      ))}
                    </ul>
                  </div>
                )}

                {solution.verified_vs_inferred_notes && (
                  <div className="text-[11px] text-ink-muted italic">
                    {solution.verified_vs_inferred_notes}
                  </div>
                )}

                <div className="pt-2 border-t border-border-subtle space-y-2">
                  <input
                    type="text"
                    value={patchGuidance}
                    onChange={(e) => setPatchGuidance(e.target.value)}
                    placeholder="Optional patch instructions (e.g. keep backwards-compatible method signature)..."
                    className="w-full rounded-md border border-border-subtle bg-surface-0 px-3 py-1.5 text-xs placeholder:text-ink-muted focus:border-accent-violet focus:outline-none"
                  />
                  <button
                    type="button"
                    onClick={handleGeneratePatch}
                    disabled={busyStep !== null}
                    className="w-full inline-flex items-center justify-center gap-1.5 rounded-md bg-accent-violet px-4 py-2 text-xs font-medium text-white hover:bg-accent-violet/90 disabled:opacity-50 cursor-pointer"
                  >
                    <FileDiff className={`h-3.5 w-3.5 ${busyStep === "patch" ? "animate-spin" : ""}`} />
                    {busyStep === "patch" ? "Generating Patch..." : "Generate Proposed Code Patch"}
                  </button>
                </div>
              </div>
            </div>
          )}

          {/* 3. File-by-File Code Diff Viewer */}
          {patchFiles.length > 0 && (
            <div className="rounded-lg border border-border-subtle bg-surface-1 p-5 space-y-4 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h3 className="text-sm font-semibold flex items-center gap-2">
                    <FileDiff className="h-4 w-4 text-accent-cyan" />
                    Proposed Code Patch ({patch.status ?? "PROPOSED"})
                  </h3>
                  <p className="text-ink-secondary mt-0.5">{patch.summary}</p>
                </div>
                <div className="flex items-center gap-2">
                  <span className="font-mono text-emerald-500">+{patch.total_additions ?? 0}</span>
                  <span className="font-mono text-rose-500">-{patch.total_deletions ?? 0}</span>
                  <button
                    type="button"
                    onClick={handleRejectPatch}
                    disabled={busyStep !== null || patch.status === "REJECTED"}
                    className="inline-flex items-center gap-1 rounded-md border border-rose-500/30 bg-rose-500/10 px-2.5 py-1 text-[11px] font-medium text-rose-500 hover:bg-rose-500/20 disabled:opacity-50 cursor-pointer"
                  >
                    <XCircle className="h-3.5 w-3.5" />
                    Reject Patch
                  </button>
                </div>
              </div>

              <div className="flex flex-wrap gap-1.5">
                {patchFiles.map((pf, idx) => (
                  <button
                    key={pf.file_path}
                    type="button"
                    onClick={() => setSelectedDiffIdx(idx)}
                    className={`rounded-md border px-2.5 py-1 font-mono text-[11px] cursor-pointer ${
                      idx === selectedDiffIdx
                        ? "border-accent-violet bg-accent-violet/15 text-accent-violet"
                        : "border-border-subtle bg-surface-0 text-ink-secondary hover:text-ink-primary"
                    }`}
                  >
                    {pf.action.toUpperCase()}: {pf.file_path} (+{pf.additions}/-{pf.deletions})
                  </button>
                ))}
              </div>

              {activePatchFile && (
                <div className="space-y-2">
                  {activePatchFile.rationale && (
                    <div className="text-ink-secondary">{activePatchFile.rationale}</div>
                  )}
                  <UnifiedDiffViewer diffText={activePatchFile.unified_diff} />
                </div>
              )}
            </div>
          )}

          {/* 4. Test Recommendations & Controlled Sandbox Execution */}
          {Object.keys(investigation).length > 0 && (
            <div className="rounded-lg border border-border-subtle bg-surface-1 p-5 space-y-4 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-sm font-semibold flex items-center gap-2">
                  <FlaskConical className="h-4 w-4 text-accent-emerald" />
                  Test Assistance (Recommendations vs. Executed Runs)
                </h3>
                <span className="text-[11px] text-ink-muted">
                  Only allowlisted test commands execute inside a disposable sandbox clone
                </span>
              </div>

              <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                <div className="rounded-md border border-border-subtle bg-surface-0 p-3 space-y-2">
                  <div className="font-semibold text-ink-primary">
                    Recommended Tests (Not Yet Executed)
                  </div>
                  {(testResults.recommended_existing_tests ?? []).map((t) => (
                    <div key={t.file_path} className="text-ink-secondary font-mono text-[11px]">
                      • {t.file_path} ({t.confidence})
                    </div>
                  ))}
                  {(testResults.recommended_new_tests ?? []).map((t, i) => (
                    <div key={i} className="text-ink-secondary">
                      + Recommended new test: {t}
                    </div>
                  ))}
                  {(testResults.recommended_existing_tests ?? []).length === 0 &&
                    (testResults.recommended_new_tests ?? []).length === 0 && (
                      <div className="text-ink-muted">No specific test targets listed.</div>
                    )}
                </div>

                <div className="rounded-md border border-border-subtle bg-surface-0 p-3 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="font-semibold text-ink-primary">Run Allowlisted Test Suite</div>
                    {testPreview && (
                      <span className="rounded bg-surface-2 px-2 py-0.5 font-mono text-[10px] text-ink-secondary">
                        Detected: {testPreview.detected_project_type}
                      </span>
                    )}
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                    <select
                      aria-label="Test runner profile"
                      value={runnerProfile}
                      onChange={(e) => {
                        const next = e.target.value;
                        setRunnerProfile(next);
                        if (next !== "pytest") setTargetTestPaths("");
                      }}
                      className="rounded-md border border-border-subtle bg-surface-1 px-2.5 py-1.5 text-xs font-mono"
                    >
                      {(testPreview?.available_profiles ?? [
                        { profile: "maven_test", label: "Maven Test (Java)", compatible: true },
                        { profile: "gradle_test", label: "Gradle Test (Java/Kotlin)", compatible: true },
                        { profile: "pytest", label: "Pytest (Python)", compatible: true },
                        { profile: "npm_test", label: "NPM Test (JavaScript/TypeScript)", compatible: true },
                      ]).map((opt) => (
                        <option key={opt.profile} value={opt.profile}>
                          {opt.profile} — {opt.label}
                          {!opt.compatible ? " (incompatible)" : ""}
                        </option>
                      ))}
                    </select>
                    <input
                      type="text"
                      value={targetTestPaths}
                      disabled={selectedProfileInfo ? !selectedProfileInfo.supports_paths : runnerProfile !== "pytest"}
                      onChange={(e) => setTargetTestPaths(e.target.value)}
                      placeholder={
                        runnerProfile === "pytest"
                          ? "Optional pytest paths (comma-separated)"
                          : "Path filter only used for pytest"
                      }
                      className="rounded-md border border-border-subtle bg-surface-1 px-2.5 py-1.5 text-xs font-mono disabled:opacity-50"
                    />
                  </div>

                  {/* Pre-execution Command & Environment Preview */}
                  <div className="rounded border border-border-subtle bg-surface-1 p-2.5 space-y-1 text-[11px]">
                    <div className="flex flex-wrap justify-between gap-2">
                      <span className="text-ink-muted">Selected profile:</span>
                      <span className="font-mono text-ink-primary">{runnerProfile}</span>
                    </div>
                    <div className="flex flex-wrap justify-between gap-2">
                      <span className="text-ink-muted">Detected project type:</span>
                      <span className="font-mono text-ink-primary">
                        {testPreview?.detected_project_type ?? "Detecting..."}
                      </span>
                    </div>
                    <div className="flex flex-wrap justify-between gap-2">
                      <span className="text-ink-muted">Exact command:</span>
                      <code className="font-mono text-accent-cyan">
                        {plannedTestCommand || "Loading..."}
                      </code>
                    </div>
                    <div className="flex flex-wrap justify-between gap-2">
                      <span className="text-ink-muted">Working directory:</span>
                      <code className="font-mono text-ink-secondary">
                        {testPreview?.working_directory ?? "disposable-sandbox-clone/"}
                      </code>
                    </div>
                  </div>

                  {selectedProfileInfo && !selectedProfileInfo.compatible && (
                    <div className="rounded border border-amber-500/30 bg-amber-500/10 px-2.5 py-2 text-[11px] text-amber-500">
                      {selectedProfileInfo.reason}
                    </div>
                  )}

                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <label className="inline-flex items-center gap-1.5 text-ink-secondary cursor-pointer">
                      <input
                        type="checkbox"
                        checked={applyPatchInTests}
                        onChange={(e) => setApplyPatchInTests(e.target.checked)}
                      />
                      Apply proposed patch inside disposable sandbox
                    </label>
                    <button
                      type="button"
                      onClick={handleRunTests}
                      disabled={
                        busyStep !== null ||
                        Boolean(selectedProfileInfo && !selectedProfileInfo.compatible)
                      }
                      className="inline-flex items-center gap-1.5 rounded-md bg-accent-emerald px-3 py-1.5 text-xs font-medium text-white hover:bg-accent-emerald/90 disabled:opacity-50 cursor-pointer"
                    >
                      <Play className={`h-3 w-3 ${busyStep === "tests" ? "animate-spin" : ""}`} />
                      {busyStep === "tests" ? "Running Sandbox Tests..." : "Run Approved Tests"}
                    </button>
                  </div>
                </div>
              </div>

              {executedRuns.length > 0 && (
                <div className="space-y-2">
                  <div className="font-semibold text-ink-primary">Executed Test Results</div>
                  {executedRuns.map((run, idx) => {
                    const statusMeta = TEST_STATUS_META[run.status] ?? {
                      label: String(run.status).toUpperCase(),
                      classes: "bg-rose-500/15 text-rose-500",
                    };
                    return (
                      <div
                        key={idx}
                        className="rounded-md border border-border-subtle bg-surface-0 p-3 space-y-2"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-[11px]">
                          <span className="inline-flex items-center gap-1.5">
                            <Terminal className="h-3.5 w-3.5 text-accent-cyan" />
                            <span>{run.command}</span>
                          </span>
                          <span className={`rounded px-2 py-0.5 uppercase ${statusMeta.classes}`}>
                            {statusMeta.label} (exit {run.exit_code ?? "n/a"}, {run.duration_ms}ms)
                          </span>
                        </div>
                        <div className="flex flex-wrap gap-3 text-[10px] font-mono text-ink-muted">
                          <span>Profile: {run.runner_profile}</span>
                          {run.detected_project_type && (
                            <span>Project: {run.detected_project_type}</span>
                          )}
                          {run.working_directory && (
                            <span>Workdir: {run.working_directory}</span>
                          )}
                        </div>
                        {run.test_summary && run.test_summary.total !== null && (
                          <div className="flex flex-wrap gap-2 font-mono text-[10px]">
                            <span className="rounded bg-surface-1 px-2 py-0.5 text-ink-primary">
                              Tests run: {run.test_summary.total}
                            </span>
                            <span className="rounded bg-emerald-500/10 px-2 py-0.5 text-emerald-500">
                              Passed: {run.test_summary.passed ?? 0}
                            </span>
                            <span className="rounded bg-rose-500/10 px-2 py-0.5 text-rose-500">
                              Failures: {run.test_summary.failures ?? 0}
                            </span>
                            <span className="rounded bg-orange-500/10 px-2 py-0.5 text-orange-400">
                              Errors: {run.test_summary.errors ?? 0}
                            </span>
                            <span className="rounded bg-surface-1 px-2 py-0.5 text-ink-muted">
                              Skipped: {run.test_summary.skipped ?? 0}
                            </span>
                          </div>
                        )}
                        {run.status_reason && (
                          <div
                            className={`rounded border px-2.5 py-1.5 text-[11px] ${
                              run.status === "PASSED"
                                ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-500"
                                : run.status === "ENVIRONMENT_ERROR"
                                ? "border-orange-500/30 bg-orange-500/10 text-orange-400"
                                : "border-rose-500/30 bg-rose-500/10 text-rose-500"
                            }`}
                          >
                            {run.status_reason}
                          </div>
                        )}
                        {(run.failing_tests ?? []).length > 0 && (
                          <div className="rounded border border-border-subtle bg-surface-1 p-2.5 space-y-1.5 text-[11px]">
                            <div className="font-semibold text-ink-primary">
                              Failing / Errored Tests ({(run.failing_tests ?? []).length})
                            </div>
                            <ul className="space-y-1.5">
                              {(run.failing_tests ?? []).map((ft, ftIdx) => (
                                <li
                                  key={`${ft.test_name}-${ftIdx}`}
                                  className="rounded border border-border-subtle bg-surface-0 px-2 py-1.5 space-y-0.5"
                                >
                                  <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-[10px]">
                                    <span className="text-ink-primary font-semibold">
                                      {ft.test_name}
                                    </span>
                                    <span className="rounded bg-rose-500/10 px-1.5 py-0.5 uppercase text-rose-400">
                                      {ft.kind}
                                    </span>
                                  </div>
                                  {ft.exception_type && (
                                    <div className="font-mono text-[10px] text-ink-muted">
                                      {ft.exception_type}
                                    </div>
                                  )}
                                  {(ft.root_cause || ft.message) && (
                                    <div className="font-mono text-[10px] text-ink-secondary break-all">
                                      {ft.root_cause || ft.message}
                                    </div>
                                  )}
                                </li>
                              ))}
                            </ul>
                          </div>
                        )}
                        {(run.stdout || run.stderr) && (
                          <pre className="max-h-40 overflow-auto rounded bg-surface-1 p-2 text-[11px] font-mono text-ink-secondary">
                            {run.stdout}
                            {run.stderr ? `\n[stderr]\n${run.stderr}` : ""}
                          </pre>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          )}

          {/* 5. Human Approval & GitHub Action Execution */}
          {patchFiles.length > 0 && (
            <div className="rounded-lg border border-border-subtle bg-surface-1 p-5 space-y-4 text-xs">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <h3 className="text-sm font-semibold flex items-center gap-2">
                    <ShieldAlert className="h-4 w-4 text-amber-500" />
                    Human Approval & GitHub MCP Actions
                  </h3>
                  <p className="text-ink-secondary mt-0.5">
                    Every external GitHub write operation requires explicit human approval before execution.
                  </p>
                </div>

                <div className="flex flex-wrap items-center gap-3">
                  <label className="inline-flex items-center gap-1.5 text-ink-secondary cursor-pointer">
                    <input
                      type="checkbox"
                      checked={draftPr}
                      onChange={(e) => setDraftPr(e.target.checked)}
                    />
                    Open as Draft PR
                  </label>
                  <button
                    type="button"
                    onClick={handleCreateProposals}
                    disabled={busyStep !== null || patch.status === "REJECTED"}
                    className="inline-flex items-center gap-1.5 rounded-md bg-accent-violet px-3.5 py-1.5 text-xs font-medium text-white hover:bg-accent-violet/90 disabled:opacity-50 cursor-pointer"
                  >
                    <GitBranch className="h-3.5 w-3.5" />
                    Propose GitHub Actions
                  </button>
                </div>
              </div>

              <div className="flex flex-wrap gap-2">
                {ALL_PROPOSAL_ACTIONS.map((item) => {
                  const active = selectedActions.includes(item.type);
                  return (
                    <label
                      key={item.type}
                      className={`inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-[11px] cursor-pointer ${
                        active
                          ? "border-accent-violet/40 bg-accent-violet/10 text-ink-primary"
                          : "border-border-subtle bg-surface-0 text-ink-muted"
                      }`}
                    >
                      <input
                        type="checkbox"
                        checked={active}
                        onChange={(e) =>
                          setSelectedActions((prev) =>
                            e.target.checked
                              ? [...prev, item.type]
                              : prev.filter((a) => a !== item.type)
                          )
                        }
                      />
                      {item.label}
                    </label>
                  );
                })}
              </div>

              {patch.pr_url && (
                <div className="flex items-center justify-between gap-2 rounded-md border border-emerald-500/30 bg-emerald-500/10 px-4 py-2.5 text-xs">
                  <span className="font-medium text-emerald-500">
                    Pull Request #{patch.pr_number ?? ""} Created Successfully
                  </span>
                  <a
                    href={patch.pr_url}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 font-mono text-accent-cyan hover:underline"
                  >
                    {patch.pr_url}
                    <ExternalLink className="h-3.5 w-3.5" />
                  </a>
                </div>
              )}

              {(detail?.proposals ?? []).length > 0 && (
                <div className="space-y-3">
                  {(detail?.proposals ?? []).map((prop) => {
                    const meta = PROPOSAL_STATUS_META[prop.status];
                    const busyThis = busyStep === `prop:${prop.id}`;
                    return (
                      <div
                        key={prop.id}
                        className="rounded-md border border-border-subtle bg-surface-0 p-4 space-y-2.5"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex items-center gap-2">
                            <GitCommitHorizontal className="h-4 w-4 text-accent-violet" />
                            <span className="rounded bg-surface-2 px-1.5 py-0.5 font-mono text-[10px]">
                              {prop.action_type}
                            </span>
                            <span className="font-semibold text-ink-primary">{prop.title}</span>
                          </div>
                          <span
                            className={`rounded-md border px-2 py-0.5 text-[10px] font-medium ${meta.classes}`}
                          >
                            {meta.label}
                          </span>
                        </div>

                        <p className="text-ink-secondary">{prop.rationale}</p>

                        <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                          <span className="font-mono text-[10px] text-ink-muted">
                            Target: {String(prop.payload_json.owner ?? "")}/{String(prop.payload_json.repo ?? "")} · Branch:{" "}
                            {String(prop.payload_json.branch ?? prop.payload_json.head ?? "—")}
                          </span>

                          <div className="flex items-center gap-2">
                            {prop.status === "PENDING_APPROVAL" && (
                              <>
                                <button
                                  type="button"
                                  disabled={busyStep !== null || patch.status === "REJECTED"}
                                  onClick={() => handleProposalAction(prop, "approve")}
                                  className="inline-flex items-center gap-1 rounded bg-emerald-600 px-2.5 py-1 text-[11px] font-medium text-white hover:bg-emerald-500 disabled:opacity-50 cursor-pointer"
                                >
                                  <ThumbsUp className="h-3 w-3" />
                                  Approve
                                </button>
                                <button
                                  type="button"
                                  disabled={busyStep !== null}
                                  onClick={() => handleProposalAction(prop, "reject")}
                                  className="inline-flex items-center gap-1 rounded border border-rose-500/30 bg-rose-500/10 px-2.5 py-1 text-[11px] font-medium text-rose-500 hover:bg-rose-500/20 disabled:opacity-50 cursor-pointer"
                                >
                                  <ThumbsDown className="h-3 w-3" />
                                  Reject
                                </button>
                              </>
                            )}
                            {prop.status === "APPROVED" && (
                              <button
                                type="button"
                                disabled={busyStep !== null || patch.status === "REJECTED"}
                                onClick={() => handleProposalAction(prop, "execute")}
                                className="inline-flex items-center gap-1 rounded bg-accent-violet px-3 py-1 text-[11px] font-medium text-white hover:bg-accent-violet/90 disabled:opacity-50 cursor-pointer"
                              >
                                <RefreshCw className={`h-3 w-3 ${busyThis ? "animate-spin" : ""}`} />
                                {busyThis ? "Executing MCP Tool..." : "Execute via MCP"}
                              </button>
                            )}
                          </div>
                        </div>

                        {prop.logs.map((lg) => (
                          <div
                            key={lg.id}
                            className={`rounded border px-3 py-2 text-[11px] ${
                              lg.status === "SUCCESS"
                                ? "border-emerald-500/25 bg-emerald-500/5 text-ink-primary"
                                : "border-rose-500/25 bg-rose-500/5 text-rose-500"
                            }`}
                          >
                            <div className="flex flex-wrap items-center justify-between gap-2 font-mono">
                              <span>
                                MCP Tool: {lg.mcp_tool_name} · {lg.status}
                              </span>
                              {lg.github_url && (
                                <a
                                  href={lg.github_url}
                                  target="_blank"
                                  rel="noreferrer"
                                  className="text-accent-cyan hover:underline inline-flex items-center gap-1"
                                >
                                  View on GitHub
                                  <ExternalLink className="h-3 w-3" />
                                </a>
                              )}
                            </div>
                            {lg.error_message && <div className="mt-1">{lg.error_message}</div>}
                          </div>
                        ))}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
