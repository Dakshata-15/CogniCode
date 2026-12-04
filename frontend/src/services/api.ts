import type {
  AskQuestionResponse,
  BenchmarkQuestion,
  BenchmarkResult,
  BenchmarkRunSummaryResponse,
  ChatMessage,
  Conversation,
  ExplorerSearchResponse,
  FileContentResponse,
  GenerateEmbeddingsResponse,
  HealthStatus,
  PublicSettings,
  Repository,
  RepositoryListResponse,
  RepositoryTreeResponse,
  RetrievalMode,
  RetrievalSearchResponse,
  SearchEngineMode,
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
};
