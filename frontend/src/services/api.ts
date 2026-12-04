import type {
  BenchmarkQuestion,
  BenchmarkResult,
  BenchmarkRunSummaryResponse,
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
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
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
    let detail = `Request failed with status ${response.status}`;
    try {
      const body = (await response.json()) as { detail?: string };
      if (body?.detail) {
        detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
      }
    } catch {
      // Ignore JSON parse error on non-JSON error responses
    }
    throw new ApiError(response.status, detail);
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
      repoSlug ? `/benchmarks/questions?repo_slug=${encodeURIComponent(repoSlug)}` : "/benchmarks/questions"
    ),
  seedBenchmarkQuestions: () =>
    request<{ inserted: number; total: number }>("/benchmarks/seed", { method: "POST" }),
  runBenchmark: (repositoryId: string, runName: string, modes: RetrievalMode[]) =>
    request<BenchmarkRunSummaryResponse>("/benchmarks/run", {
      method: "POST",
      body: JSON.stringify({ repository_id: repositoryId, run_name: runName, modes }),
    }),
  listBenchmarkResults: () => request<BenchmarkResult[]>("/benchmarks/results"),
};
