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
  | "DATA_ACCESS"
  | "TYPE_REFERENCE";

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
  llm_provider: string;
  embedding_provider?: string;
  embedding_model?: string;
  openai_embedding_model: string;
  openai_chat_model: string;
  embedding_dimensions: number;
  enable_reranker: boolean;
  openai_configured: boolean;
  embedding_configured?: boolean;
  llm_configured: boolean;
  github_token_configured: boolean;
  webhook_secret_configured: boolean;
  github_mcp_mode?: string;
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
  remote_head_sha?: string | null;
  remote_checked_at?: string | null;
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

export type SearchEngineMode = "hybrid" | "bm25" | "vector";

export interface RetrievedChunk {
  chunk_id: string;
  repository_id: string;
  version_id: string;
  file_path: string;
  language: string;
  symbol_name: string | null;
  chunk_type: string;
  start_line: number;
  end_line: number;
  content: string;
  score: number;
  retrieval_method: string;
  bm25_score: number | null;
  bm25_rank: number | null;
  vector_score: number | null;
  vector_rank: number | null;
  rrf_score: number | null;
}

export interface RetrievalSearchResponse {
  repository_id: string;
  version_id: string;
  query: string;
  mode: string;
  total: number;
  latency_ms: number;
  vector_used: boolean;
  bm25_used: boolean;
  degraded_reason: string | null;
  results: RetrievedChunk[];
}

export interface GenerateEmbeddingsResponse {
  repository_id: string;
  version_id: string;
  total_chunks: number;
  reused_from_cache: number;
  newly_embedded: number;
  model_name: string;
}

export type RetrievalMode = "BM25" | "VECTOR" | "HYBRID_RRF" | "HYBRID_RERANK";

export interface BenchmarkQuestion {
  id: string;
  repository_id: string | null;
  repo_slug: string;
  question: string;
  expected_answer: string;
  ground_truth_files: string[];
  ground_truth_ranges: Record<string, unknown>[];
  ground_truth_symbols: string[];
  expected_evidence_state: string;
  category: string;
  created_at: string;
}

export interface BenchmarkResult {
  id: string;
  run_name: string;
  retrieval_mode: RetrievalMode;
  config_json: Record<string, unknown>;
  recall_at_5: number;
  mrr: number;
  retrieval_latency_ms: number;
  end_to_end_latency_ms: number | null;
  citation_validity_rate: number;
  citation_precision: number;
  citation_relevance: number | null;
  answer_correctness: number | null;
  abstention_accuracy: number;
  per_question_results: {
    question_id: string;
    question: string;
    category: string;
    ground_truth_files: string[];
    top_retrieved_files: string[];
    recall_at_5: number;
    reciprocal_rank: number;
    latency_ms: number;
  }[];
  created_at: string;
}

export type BenchmarkEvaluationStatus =
  | "COMPLETED"
  | "SKIPPED_QUOTA"
  | "DEGRADED"
  | "FAILED"
  | "SKIPPED";

export interface ModeEvaluationReport {
  mode: RetrievalMode;
  status: BenchmarkEvaluationStatus;
  reason: string | null;
  retry_hint: string | null;
  result_id: string | null;
}

export interface BenchmarkRunSummaryResponse {
  repository_id: string;
  version_id: string;
  questions_evaluated: number;
  status?: BenchmarkEvaluationStatus;
  results: BenchmarkResult[];
  skipped_modes: {
    mode: RetrievalMode;
    reason: string;
    status?: BenchmarkEvaluationStatus;
    retry_hint?: string | null;
  }[];
  mode_reports?: ModeEvaluationReport[];
}

export type EvidenceStatus =
  | "VERIFIED"
  | "PARTIALLY_VERIFIED"
  | "INSUFFICIENT_EVIDENCE";

export type MessageRole = "USER" | "ASSISTANT";

export interface Citation {
  file_path: string;
  start_line: number;
  end_line: number;
  quoted_snippet: string;
  explanation: string;
  claim_statement: string;
  claim_type: string;
  verified: boolean;
}

export interface Conversation {
  id: string;
  repository_id: string;
  version_id: string | null;
  title: string;
  created_at: string;
  updated_at: string;
}

export interface ChatMessage {
  id: string;
  conversation_id: string;
  role: MessageRole;
  content: string;
  evidence_status: EvidenceStatus | null;
  citations_json: Citation[];
  retrieval_debug_json: Record<string, unknown>;
  created_at: string;
}

export interface AskQuestionResponse {
  conversation_id: string;
  user_message: ChatMessage;
  assistant_message: ChatMessage;
  evidence_status: EvidenceStatus;
  citations: Citation[];
  rejected_citations: Record<string, unknown>[];
  retrieval_mode: string;
  degraded_reason: string | null;
  latency_ms: number;
}

export interface RetrievedEvidenceSnippet {
  file_path: string;
  symbol_name: string | null;
  start_line: number;
  end_line: number;
  language: string;
  score: number;
  content: string;
}

export interface LLMUnavailableDetail {
  code: string;
  message: string;
  provider?: string;
  model?: string;
  retrieval_mode?: string;
  degraded_reason?: string | null;
  retrieved_chunks?: RetrievedEvidenceSnippet[];
}

export interface GraphNode {
  id: string;
  file_id: string;
  label: string;
  file_path: string;
  module: string;
  node_type: string;
  language: string;
  line_count: number;
  start_line: number;
  end_line: number;
  is_important: boolean;
  is_test: boolean;
  annotations: string[];
  symbol_count: number;
  in_degree: number;
  out_degree: number;
}

export interface GraphEdge {
  id: string;
  source: string;
  target: string;
  dependency_type: DependencyType;
  confidence: DependencyConfidence;
  target_name: string;
  evidence_lines: number[];
  label: string;
}

export interface ArchitectureGraphResponse {
  repository_id: string;
  version_id: string;
  commit_sha: string;
  nodes: GraphNode[];
  edges: GraphEdge[];
  modules: string[];
  node_type_counts: Record<string, number>;
  total_nodes_available: number;
  truncated: boolean;
}

export interface ConnectedEdge {
  edge: GraphEdge;
  peer: GraphNode;
}

export interface NodeDetailResponse {
  repository_id: string;
  version_id: string;
  node: GraphNode;
  symbols: SymbolSummary[];
  incoming_edges: ConnectedEdge[];
  outgoing_edges: ConnectedEdge[];
}

export interface ImpactPathStep {
  from_node_id: string;
  from_label: string;
  from_file_path: string;
  to_node_id: string;
  to_label: string;
  to_file_path: string;
  dependency_type: DependencyType;
  confidence: DependencyConfidence;
  evidence_lines: number[];
  explanation: string;
}

export interface ImpactedComponent {
  node: GraphNode;
  impact_level: string;
  depth: number;
  confidence: DependencyConfidence;
  reason: string;
  evidence_lines: number[];
  dependency_path: ImpactPathStep[];
}

export interface ImpactSummaryStats {
  direct_dependents_count: number;
  indirect_impacts_count: number;
  related_tests_count: number;
  outgoing_dependencies_count: number;
  affected_modules_count: number;
  cycles_detected: number;
  max_depth_reached: number;
  truncated: boolean;
}

export interface ImpactReportResponse {
  repository_id: string;
  version_id: string;
  commit_sha: string;
  target_node: GraphNode;
  target_symbol: SymbolSummary | null;
  summary: ImpactSummaryStats;
  direct_dependents: ImpactedComponent[];
  indirect_impacts: ImpactedComponent[];
  related_tests: ImpactedComponent[];
  outgoing_dependencies: ConnectedEdge[];
  affected_modules: string[];
  limitations: string[];
}

export interface ImpactPathsResponse {
  repository_id: string;
  version_id: string;
  target_node_id: string;
  affected_node_id: string;
  paths: ImpactPathStep[][];
}

export interface ComponentOption {
  node_id: string;
  file_path: string;
  label: string;
  node_type: string;
  language: string;
  symbols: SymbolSummary[];
}

export interface RepositoryComponentsResponse {
  repository_id: string;
  version_id: string;
  commit_sha: string;
  components: ComponentOption[];
}

export type SyncTriggerType = "WEBHOOK" | "MANUAL";
export type SyncStatus = "PENDING" | "IN_PROGRESS" | "COMPLETED" | "FAILED";

export interface RenamedFile {
  old_path: string;
  new_path: string;
}

export interface CommitInfo {
  sha: string;
  message: string | null;
  author: string | null;
  committed_at: string | null;
  html_url: string | null;
}

export interface SyncEvent {
  id: string;
  repository_id: string;
  version_id: string | null;
  trigger_type: SyncTriggerType;
  delivery_id: string | null;
  from_commit_sha: string | null;
  to_commit_sha: string | null;
  commit_message: string | null;
  commit_author: string | null;
  added_files: string[];
  modified_files: string[];
  deleted_files: string[];
  renamed_files: RenamedFile[];
  change_summary: string | null;
  status: SyncStatus;
  progress_pct: number;
  error_message: string | null;
  stats_json: Record<string, unknown>;
  created_at: string;
  completed_at: string | null;
}

export interface UpdateCheckResponse {
  repository_id: string;
  branch: string;
  indexed_commit_sha: string | null;
  remote_commit_sha: string;
  has_updates: boolean;
  checked_at: string;
  remote_commit: CommitInfo;
  added_files: string[];
  modified_files: string[];
  deleted_files: string[];
  renamed_files: RenamedFile[];
  commits: CommitInfo[];
  total_commits_ahead: number;
  compare_note: string | null;
}

export interface SyncTriggerResponse {
  status: "queued" | "in_progress" | "up_to_date";
  message: string;
  sync_event: SyncEvent | null;
  indexed_commit_sha: string | null;
  remote_commit_sha: string | null;
}

export interface SyncStatusResponse {
  repository_id: string;
  is_syncing: boolean;
  active_version_id: string | null;
  indexed_commit_sha: string | null;
  remote_head_sha: string | null;
  remote_checked_at: string | null;
  latest_sync_event: SyncEvent | null;
  latest_version: RepositoryVersion | null;
}

export interface CommitCompareResponse {
  repository_id: string;
  base_sha: string;
  head_sha: string;
  status: string;
  ahead_by: number;
  behind_by: number;
  total_commits: number;
  added_files: string[];
  modified_files: string[];
  deleted_files: string[];
  renamed_files: RenamedFile[];
  commits: CommitInfo[];
}

export interface RepositoryActivityResponse {
  repository: Repository;
  indexed_commit_sha: string | null;
  remote_head_sha: string | null;
  remote_checked_at: string | null;
  has_pending_update: boolean;
  last_successful_sync_at: string | null;
  current_sync: SyncEvent | null;
  latest_sync_event: SyncEvent | null;
  sync_history: SyncEvent[];
  versions: RepositoryVersion[];
}

export interface MCPCapabilitiesResponse {
  connected: boolean;
  mode: string;
  server_name: string | null;
  available_tools: string[];
  supported_workflow_tools: string[];
  missing_tools: string[];
  write_enabled: boolean;
  error: string | null;
}

export type ProposalActionType =
  | "CREATE_ISSUE"
  | "CREATE_DRAFT_PR"
  | "SUGGEST_PATCH"
  | "CREATE_BRANCH"
  | "APPLY_PATCH"
  | "CREATE_COMMIT"
  | "CREATE_PR";

export type ProposalStatus =
  | "PENDING_APPROVAL"
  | "APPROVED"
  | "REJECTED"
  | "EXECUTED"
  | "FAILED";

export type ActionLogStatus = "SUCCESS" | "ERROR";

export interface ActionLog {
  id: string;
  proposal_id: string;
  mcp_tool_name: string;
  request_summary: Record<string, unknown>;
  response_summary: Record<string, unknown>;
  github_url: string | null;
  status: ActionLogStatus;
  error_message: string | null;
  executed_at: string;
}

export interface GithubActionProposal {
  id: string;
  repository_id: string;
  contribution_id: string | null;
  action_type: ProposalActionType;
  title: string;
  payload_json: Record<string, unknown>;
  rationale: string;
  citations_json: Array<Record<string, unknown>>;
  status: ProposalStatus;
  reviewed_at: string | null;
  created_at: string;
  logs: ActionLog[];
}

export interface ExecuteProposalResponse {
  proposal: GithubActionProposal;
  log: ActionLog;
}

export interface PatchFileItem {
  file_path: string;
  action: "modify" | "create" | "delete";
  proposed_content: string;
  unified_diff: string;
  additions: number;
  deletions: number;
  rationale: string;
}

export type TestRunStatus =
  | "PASSED"
  | "TESTS_FAILED"
  | "ENVIRONMENT_ERROR"
  | "NO_TESTS_COLLECTED"
  | "CONFIGURATION_ERROR"
  | "EXECUTION_ERROR"
  | "TIMEOUT";

export interface TestSummaryCounts {
  total: number | null;
  passed: number | null;
  failures: number | null;
  errors: number | null;
  skipped: number | null;
}

export interface FailingTestDetail {
  test_name: string;
  kind: "failure" | "error";
  exception_type: string | null;
  message: string | null;
  root_cause: string | null;
}

export interface TestProfileOption {
  profile: string;
  label: string;
  supports_paths: boolean;
  compatible: boolean;
  reason: string | null;
  planned_command: string;
}

export interface TestExecutionPreviewResponse {
  repository_id: string;
  detected_project_type: string;
  detected_systems: string[];
  recommended_profile: string;
  selected_profile: string;
  compatible: boolean;
  incompatibility_reason: string | null;
  planned_command: string;
  working_directory: string;
  available_profiles: TestProfileOption[];
}

export interface TestExecutionRun {
  runner_profile: string;
  detected_project_type?: string;
  command: string;
  working_directory?: string;
  applied_patch_files: string[];
  status: TestRunStatus;
  status_reason?: string;
  test_summary?: TestSummaryCounts | null;
  failing_tests?: FailingTestDetail[];
  exit_code: number | null;
  stdout: string;
  stderr: string;
  duration_ms: number;
  executed_at: string;
  actually_executed: boolean;
}

export interface ContributionSession {
  id: string;
  repository_id: string;
  version_id: string | null;
  issue_number: number;
  issue_url: string;
  issue_title: string;
  issue_data_json: {
    number?: number;
    title?: string;
    body?: string;
    state?: string;
    author?: string;
    labels?: string[];
    comments_count?: number;
    html_url?: string;
    comments?: Array<{ id?: number; author?: string; body?: string; created_at?: string }>;
  };
  issue_analysis_json: {
    problem_summary?: string;
    expected_behavior?: string | null;
    actual_behavior?: string | null;
    acceptance_criteria?: string[];
    constraints?: string[];
    missing_information_and_ambiguities?: string[];
    search_keywords?: string[];
    analysis_mode?: string;
  };
  investigation_json: {
    evidence_status?: string;
    insufficient_evidence?: boolean;
    insufficient_evidence_reason?: string | null;
    retrieval_mode?: string;
    degraded_reason?: string | null;
    relevant_files?: Array<{ file_path: string; symbols: string[]; relevance_reason: string }>;
    code_flow?: string;
    root_cause?: string;
    confidence?: "HIGH" | "MEDIUM" | "LOW";
    related_tests?: Array<{
      file_path: string;
      label: string;
      confidence: string;
      reason: string;
      evidence_lines: number[];
    }>;
    possible_side_effects?: string[];
    verified_citations?: Array<{
      file_path: string;
      start_line: number;
      end_line: number;
      quoted_snippet: string;
      explanation: string;
      claim_statement?: string;
      claim_type?: string;
    }>;
    rejected_citations?: Array<Record<string, unknown>>;
  };
  solution_json: {
    problem_explanation?: string;
    root_cause?: string;
    implementation_approach?: string;
    files_to_change?: Array<{ file_path: string; change_summary: string }>;
    risks_and_affected_components?: string[];
    recommended_existing_tests?: Array<{
      file_path: string;
      label: string;
      confidence: string;
      reason: string;
    }>;
    recommended_new_tests?: string[];
    verified_vs_inferred_notes?: string;
    generation_mode?: string;
  };
  patch_json: {
    version_id?: string;
    summary?: string;
    branch_name?: string;
    base_branch?: string;
    commit_message?: string;
    pr_title?: string;
    pr_body?: string;
    total_additions?: number;
    total_deletions?: number;
    files?: PatchFileItem[];
    status?: string;
    pr_url?: string | null;
    pr_number?: number | null;
  };
  test_results_json: {
    recommended_existing_tests?: Array<{
      file_path: string;
      label: string;
      confidence: string;
      reason: string;
    }>;
    recommended_new_tests?: string[];
    execution_runs?: TestExecutionRun[];
  };
  status: string;
  created_at: string;
  updated_at: string;
}

export interface ContributionDetailResponse {
  contribution: ContributionSession;
  proposals: GithubActionProposal[];
}
