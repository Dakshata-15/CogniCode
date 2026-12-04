export type VersionStatus =
  | "QUEUED"
  | "CLONING"
  | "PARSING"
  | "EMBEDDING"
  | "READY"
  | "FAILED";

export interface HealthStatus {
  status: "ok" | "degraded";
  app_name: string;
  environment: string;
  database_connected: boolean;
  pgvector_enabled: boolean;
  database_error: string | null;
  phase: string;
}

export interface PublicSettings {
  app_name: string;
  environment: string;
  max_file_size_bytes: number;
  max_repo_size_mb: number;
  allowed_github_hosts: string[];
  openai_embedding_model: string;
  openai_chat_model: string;
  embedding_dimensions: number;
  enable_reranker: boolean;
  openai_configured: boolean;
  github_token_configured: boolean;
  webhook_secret_configured: boolean;
}

export interface RepositoryVersion {
  id: string;
  repository_id: string;
  commit_sha: string;
  status: VersionStatus;
  progress_pct: number;
  error_message: string | null;
  languages_json: Record<string, number>;
  stats_json: Record<string, unknown>;
  indexed_at: string | null;
  created_at: string;
}

export interface Repository {
  id: string;
  url: string;
  owner: string;
  name: string;
  default_branch: string;
  description: string | null;
  is_private: boolean;
  active_version_id: string | null;
  latest_version: RepositoryVersion | null;
  created_at: string;
  updated_at: string;
}

export interface RepositoryListResponse {
  items: Repository[];
  total: number;
}
