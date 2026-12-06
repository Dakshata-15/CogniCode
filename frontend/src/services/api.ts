import type {
  ArchitectureGraphResponse,
  AskQuestionResponse,
  BenchmarkQuestion,
  BenchmarkResult,
  BenchmarkRunSummaryResponse,
  ChatMessage,
  CommitCompareResponse,
  ContributionDetailResponse,
  ContributionSession,
  Conversation,
  ExecuteProposalResponse,
  ExplorerSearchResponse,
  FileContentResponse,
  GenerateEmbeddingsResponse,
  GithubActionProposal,
  HealthStatus,
  ImpactPathsResponse,
  ImpactReportResponse,
  MCPCapabilitiesResponse,
  NodeDetailResponse,
  ProposalActionType,
  PublicSettings,
  Repository,
  RepositoryActivityResponse,
  RepositoryComponentsResponse,
  RepositoryListResponse,
  RepositoryTreeResponse,
  RepositoryVersion,
  RetrievalMode,
  RetrievalSearchResponse,
  SearchEngineMode,
  SyncEvent,
  SyncStatusResponse,
  SyncTriggerResponse,
  TestExecutionPreviewResponse,
  UpdateCheckResponse,
} from "../types/api";

const API_BASE = import.meta.env.VITE_API_BASE_URL ?? "/api/v1";

export class ApiError extends Error {
  status: number;
  detail: unknown;
  constructor(status: number, message: string, detail?: unknown) {
    super(message);
    this.status = status;
    this.detail = detail;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
    ...init,
  });

  if (!response.ok) {
    let message = `Request failed with status ${response.status}`;
    let rawDetail: unknown = undefined;
    try {
      const body = (await response.json()) as { detail?: unknown };
      if (body?.detail !== undefined) {
        rawDetail = body.detail;
        if (typeof body.detail === "string") {
          message = body.detail;
        } else if (
          typeof body.detail === "object" &&
          body.detail !== null &&
          "message" in body.detail &&
          typeof (body.detail as { message: unknown }).message === "string"
        ) {
          message = (body.detail as { message: string }).message;
        } else {
          message = JSON.stringify(body.detail);
        }
      }
    } catch {
      // Ignore JSON parse error on non-JSON error responses
    }
    throw new ApiError(response.status, message, rawDetail);
  }

  if (response.status === 204) {
    return undefined as T;
  }

  return (await response.json()) as T;
}

export const apiClient = {
  getHealth: () => request<HealthStatus>("/health"),
  getSettings: () => request<PublicSettings>("/settings"),
  listRepositories: () => request<RepositoryListResponse>("/repositories"),
  registerRepository: (url: string, defaultBranch?: string) =>
    request<Repository>("/repositories", {
      method: "POST",
      body: JSON.stringify({
        url,
        default_branch: defaultBranch?.trim() || undefined,
      }),
    }),
  reingestRepository: (repoId: string) =>
    request<Repository>(`/repositories/${repoId}/reingest`, { method: "POST" }),
  deleteRepository: (repoId: string) =>
    request<void>(`/repositories/${repoId}`, { method: "DELETE" }),
  getRepositoryTree: (repoId: string) =>
    request<RepositoryTreeResponse>(`/repositories/${repoId}/tree`),
  getRepositoryFile: (repoId: string, filePath: string) =>
    request<FileContentResponse>(
      `/repositories/${repoId}/files?path=${encodeURIComponent(filePath)}`
    ),
  searchExplorer: (repoId: string, query: string) =>
    request<ExplorerSearchResponse>(
      `/repositories/${repoId}/search?q=${encodeURIComponent(query)}`
    ),
  searchCode: (repoId: string, mode: SearchEngineMode, query: string, topK = 10) =>
    request<RetrievalSearchResponse>(`/repositories/${repoId}/search/${mode}`, {
      method: "POST",
      body: JSON.stringify({ query, top_k: topK }),
    }),
  generateEmbeddings: (repoId: string) =>
    request<GenerateEmbeddingsResponse>(`/repositories/${repoId}/embeddings/generate`, {
      method: "POST",
    }),
  listBenchmarkQuestions: (repoSlug?: string) =>
    request<BenchmarkQuestion[]>(
      repoSlug
        ? `/benchmarks/questions?repo_slug=${encodeURIComponent(repoSlug)}`
        : "/benchmarks/questions"
    ),
  seedBenchmarkQuestions: () =>
    request<{ inserted: number; total: number }>("/benchmarks/seed", { method: "POST" }),
  runBenchmark: (repositoryId: string, runName: string, modes: RetrievalMode[]) =>
    request<BenchmarkRunSummaryResponse>("/benchmarks/run", {
      method: "POST",
      body: JSON.stringify({ repository_id: repositoryId, run_name: runName, modes }),
    }),
  listBenchmarkResults: () => request<BenchmarkResult[]>("/benchmarks/results"),
  listConversations: (repoId: string) =>
    request<Conversation[]>(`/repositories/${repoId}/conversations`),
  createConversation: (repoId: string, title?: string) =>
    request<Conversation>(`/repositories/${repoId}/conversations`, {
      method: "POST",
      body: JSON.stringify({ title }),
    }),
  listMessages: (repoId: string, conversationId: string) =>
    request<ChatMessage[]>(
      `/repositories/${repoId}/conversations/${conversationId}/messages`
    ),
  deleteConversation: (repoId: string, conversationId: string) =>
    request<void>(`/repositories/${repoId}/conversations/${conversationId}`, {
      method: "DELETE",
    }),
  askQuestion: (repoId: string, conversationId: string, question: string, topK = 8) =>
    request<AskQuestionResponse>(
      `/repositories/${repoId}/conversations/${conversationId}/ask`,
      {
        method: "POST",
        body: JSON.stringify({ question, top_k: topK }),
      }
    ),
  listRepositoryVersions: (repoId: string) =>
    request<RepositoryVersion[]>(`/repositories/${repoId}/versions`),
  getArchitectureGraph: (
    repoId: string,
    params?: {
      versionId?: string;
      module?: string;
      nodeType?: string;
      search?: string;
      includeTests?: boolean;
      includeIsolated?: boolean;
      limit?: number;
    }
  ) => {
    const qs = new URLSearchParams();
    if (params?.versionId) qs.set("version_id", params.versionId);
    if (params?.module) qs.set("module", params.module);
    if (params?.nodeType) qs.set("node_type", params.nodeType);
    if (params?.search) qs.set("search", params.search);
    if (params?.includeTests !== undefined) qs.set("include_tests", String(params.includeTests));
    if (params?.includeIsolated !== undefined)
      qs.set("include_isolated", String(params.includeIsolated));
    if (params?.limit !== undefined) qs.set("limit", String(params.limit));
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return request<ArchitectureGraphResponse>(`/repositories/${repoId}/architecture${suffix}`);
  },
  getArchitectureNodeDetail: (repoId: string, nodeId: string, versionId?: string) => {
    const suffix = versionId ? `?version_id=${encodeURIComponent(versionId)}` : "";
    return request<NodeDetailResponse>(
      `/repositories/${repoId}/architecture/nodes/${nodeId}${suffix}`
    );
  },
  listRepositoryComponents: (repoId: string, versionId?: string) => {
    const suffix = versionId ? `?version_id=${encodeURIComponent(versionId)}` : "";
    return request<RepositoryComponentsResponse>(`/repositories/${repoId}/components${suffix}`);
  },
  runImpactAnalysis: (
    repoId: string,
    payload: {
      target_type: "file" | "symbol";
      node_id?: string;
      file_path?: string;
      symbol_id?: string;
      version_id?: string;
      max_depth?: number;
    }
  ) =>
    request<ImpactReportResponse>(`/repositories/${repoId}/impact-analysis`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getImpactPaths: (
    repoId: string,
    targetId: string,
    affectedId: string,
    versionId?: string
  ) => {
    const qs = new URLSearchParams({ target_id: targetId, affected_id: affectedId });
    if (versionId) qs.set("version_id", versionId);
    return request<ImpactPathsResponse>(
      `/repositories/${repoId}/impact-analysis/paths?${qs.toString()}`
    );
  },
  getRepositoryActivity: (repoId: string, limit = 25) =>
    request<RepositoryActivityResponse>(`/repositories/${repoId}/activity?limit=${limit}`),
  checkRepositoryUpdates: (repoId: string) =>
    request<UpdateCheckResponse>(`/repositories/${repoId}/sync/check`, {
      method: "POST",
    }),
  triggerRepositorySync: (repoId: string, force = false) =>
    request<SyncTriggerResponse>(`/repositories/${repoId}/sync`, {
      method: "POST",
      body: JSON.stringify({ force }),
    }),
  getSyncStatus: (repoId: string) =>
    request<SyncStatusResponse>(`/repositories/${repoId}/sync/status`),
  listSyncHistory: (repoId: string, limit = 50) =>
    request<SyncEvent[]>(`/repositories/${repoId}/sync/history?limit=${limit}`),
  getSyncEventDetail: (repoId: string, syncEventId: string) =>
    request<SyncEvent>(`/repositories/${repoId}/sync/events/${syncEventId}`),
  compareRepositoryCommits: (repoId: string, base?: string, head?: string) => {
    const qs = new URLSearchParams();
    if (base) qs.set("base", base);
    if (head) qs.set("head", head);
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return request<CommitCompareResponse>(`/repositories/${repoId}/commits/compare${suffix}`);
  },
  getMcpCapabilities: () => request<MCPCapabilitiesResponse>("/mcp/capabilities"),
  listContributions: (repoId: string) =>
    request<ContributionSession[]>(`/repositories/${repoId}/contributions`),
  analyzeIssue: (repoId: string, issueRef: string) =>
    request<ContributionDetailResponse>(`/repositories/${repoId}/contributions/analyze-issue`, {
      method: "POST",
      body: JSON.stringify({ issue_ref: issueRef }),
    }),
  getContributionDetail: (repoId: string, contributionId: string) =>
    request<ContributionDetailResponse>(
      `/repositories/${repoId}/contributions/${contributionId}`
    ),
  investigateContribution: (repoId: string, contributionId: string, topK = 10) =>
    request<ContributionDetailResponse>(
      `/repositories/${repoId}/contributions/${contributionId}/investigate`,
      { method: "POST", body: JSON.stringify({ top_k: topK }) }
    ),
  generateContributionPatch: (
    repoId: string,
    contributionId: string,
    instructions?: string
  ) =>
    request<ContributionDetailResponse>(
      `/repositories/${repoId}/contributions/${contributionId}/patch`,
      { method: "POST", body: JSON.stringify({ instructions: instructions || undefined }) }
    ),
  rejectContributionPatch: (repoId: string, contributionId: string) =>
    request<ContributionDetailResponse>(
      `/repositories/${repoId}/contributions/${contributionId}/patch/reject`,
      { method: "POST" }
    ),
  previewContributionTests: (repoId: string, runnerProfile?: string) => {
    const suffix = runnerProfile
      ? `?runner_profile=${encodeURIComponent(runnerProfile)}`
      : "";
    return request<TestExecutionPreviewResponse>(
      `/repositories/${repoId}/tests/preview${suffix}`
    );
  },
  runContributionTests: (
    repoId: string,
    contributionId: string,
    payload: { runner_profile: string; target_test_paths?: string[]; apply_patch?: boolean }
  ) =>
    request<ContributionDetailResponse>(
      `/repositories/${repoId}/contributions/${contributionId}/tests/run`,
      { method: "POST", body: JSON.stringify(payload) }
    ),
  createContributionProposals: (
    repoId: string,
    contributionId: string,
    actions: ProposalActionType[],
    draftPr = true
  ) =>
    request<ContributionDetailResponse>(
      `/repositories/${repoId}/contributions/${contributionId}/proposals`,
      { method: "POST", body: JSON.stringify({ actions, draft_pr: draftPr }) }
    ),
  approveProposal: (repoId: string, proposalId: string) =>
    request<GithubActionProposal>(`/repositories/${repoId}/proposals/${proposalId}/approve`, {
      method: "POST",
    }),
  rejectProposal: (repoId: string, proposalId: string, reason?: string) =>
    request<GithubActionProposal>(`/repositories/${repoId}/proposals/${proposalId}/reject`, {
      method: "POST",
      body: JSON.stringify({ reason: reason || undefined }),
    }),
  executeProposal: (repoId: string, proposalId: string) =>
    request<ExecuteProposalResponse>(`/repositories/${repoId}/proposals/${proposalId}/execute`, {
      method: "POST",
    }),
};
