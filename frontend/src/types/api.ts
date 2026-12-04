export type VersionStatus =
  | "QUEUED"
  | "CLONING"
  | "DISCOVERING_FILES"
  | "PARSING"
  | "INDEXING"
  | "EMBEDDING"
  | "COMPLETED"
  | "READY"
  | "FAILED";

export type SymbolType =
  | "CLASS"
  | "FUNCTION"
  | "METHOD"
  | "INTERFACE"
  | "CONTROLLER"
  | "SERVICE"
  | "REPOSITORY"
  | "ENTITY"
  | "ENDPOINT";

export type DependencyType =
  | "IMPORT"
  | "CALL"
  | "INJECTS"
  | "EXTENDS"
  | "IMPLEMENTS"
  | "HTTP_ROUTE"
  | "DATA_ACCESS";

export type DependencyConfidence = "VERIFIED_STATIC" | "INFERRED";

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
  stats_json: {
    files_indexed?: number;
    symbols_extracted?: number;
    dependencies_extracted?: number;
    chunks_created?: number;
    excluded_ignored?: number;
    excluded_binary_or_large?: number;
    excluded_secrets?: number;
    parse_warnings_count?: number;
    [key: string]: unknown;
  };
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

export interface TreeNode {
  name: string;
  path: string;
  node_type: "dir" | "file";
  language: string | null;
  line_count: number | null;
  is_important: boolean;
  symbol_count: number;
  children: TreeNode[];
}

export interface RepositoryTreeResponse {
  repository_id: string;
  version_id: string;
  commit_sha: string;
  total_files: number;
  languages: Record<string, number>;
  tree: TreeNode[];
}

export interface SymbolSummary {
  id: string;
  name: string;
  qualified_name: string;
  symbol_type: SymbolType;
  annotations: string[];
  signature: string | null;
  start_line: number;
  end_line: number;
  parent_symbol_id: string | null;
}

export interface FileDependencySummary {
  target_name: string;
  target_file_path: string | null;
  dependency_type: DependencyType;
  confidence: DependencyConfidence;
  evidence_line: number;
}

export interface FileContentResponse {
  repository_id: string;
  version_id: string;
  file_path: string;
  language: string;
  sha256: string;
  size_bytes: number;
  line_count: number;
  is_important: boolean;
  content: string;
  symbols: SymbolSummary[];
  dependencies: FileDependencySummary[];
}

export interface ExplorerSearchHit {
  hit_type: "file" | "symbol";
  file_path: string;
  language: string;
  symbol_name: string | null;
  symbol_type: SymbolType | null;
  start_line: number | null;
  end_line: number | null;
}

export interface ExplorerSearchResponse {
  query: string;
  hits: ExplorerSearchHit[];
}
