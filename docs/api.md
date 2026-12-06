# CogniCode REST API Reference

All endpoints are served under `/api/v1`. OpenAPI/Swagger documentation is available at `/docs`.

## Health & Settings
- `GET /api/v1/health` — Database (`SELECT 1`) and `pgvector` extension readiness status.
- `GET /api/v1/settings` — Public runtime capability flags (never exposes API keys or webhook secrets).

## Repositories & Code Explorer
- `POST /api/v1/repositories` — Validate a public GitHub URL and enqueue initial ingestion (`202` / `201`).
- `GET /api/v1/repositories` — List all tracked repositories and active snapshot summaries.
- `GET /api/v1/repositories/{repo_id}` — Fetch repository details and ingestion progress.
- `POST /api/v1/repositories/{repo_id}/reingest` — Trigger full re-ingestion of the repository (`202 Accepted`).
- `DELETE /api/v1/repositories/{repo_id}` — Delete a repository and cascade-delete snapshots, chunks, chats, sync events, and contribution sessions (`204 No Content`).
- `GET /api/v1/repositories/{repo_id}/tree` — Nested file tree for the active repository snapshot.
- `GET /api/v1/repositories/{repo_id}/files?path=...` — Source code, AST symbols, and file dependencies (traversal/backslash/drive payloads rejected with `400`).
- `GET /api/v1/repositories/{repo_id}/search?q=...` — Escaped `ILIKE` search across indexed file paths and AST symbols.

## Hybrid Retrieval & Embeddings
- `POST /api/v1/repositories/{repo_id}/search/bm25` — BM25 lexical search over indexed `code_chunks`.
- `POST /api/v1/repositories/{repo_id}/search/vector` — `pgvector` cosine similarity search (`503`/degraded if snapshot has 0 embeddings).
- `POST /api/v1/repositories/{repo_id}/search/hybrid` — Reciprocal Rank Fusion (`rrf_k=60`) with configurable `allow_bm25_fallback`.
- `POST /api/v1/repositories/{repo_id}/embeddings/generate` — Generate and store `pgvector` embeddings for missing chunks.

## Evidence-Verified RAG Chat
- `GET /api/v1/repositories/{repo_id}/conversations` — List conversations scoped to the repository.
- `POST /api/v1/repositories/{repo_id}/conversations` — Create a new conversation bound to the active snapshot (`201 Created`).
- `GET /api/v1/repositories/{repo_id}/conversations/{conversation_id}/messages` — Retrieve ordered chat history with verification status and line citations.
- `POST /api/v1/repositories/{repo_id}/conversations/{conversation_id}/ask` — Retrieve code evidence, query configured LLM, verify citations against PostgreSQL, and persist grounded response.
- `DELETE /api/v1/repositories/{repo_id}/conversations/{conversation_id}` — Delete conversation (`204 No Content`).

## Architecture Visualization & Impact Analysis
- `GET /api/v1/repositories/{repo_id}/versions` — List indexed snapshot versions for a repository.
- `GET /api/v1/repositories/{repo_id}/architecture` — Deduplicated architectural node/edge graph with module, node type, search, test, and limit filters.
- `GET /api/v1/repositories/{repo_id}/architecture/nodes/{node_id}` — Component details, AST symbols, and incoming/outgoing edges.
- `GET /api/v1/repositories/{repo_id}/architecture/nodes/{node_id}/dependencies` — Direct incoming/outgoing dependencies for a node.
- `GET /api/v1/repositories/{repo_id}/components` — Searchable flat component & symbol directory.
- `POST /api/v1/repositories/{repo_id}/impact-analysis` — Reverse-dependency BFS blast radius report (`direct_dependents`, `indirect_impacts`, `related_tests`, cycles, static limitations).
- `GET /api/v1/repositories/{repo_id}/impact-analysis/paths` — Bounded simple dependency paths between an impacted dependent and target file.

## Incremental Synchronization & GitHub Webhooks
- `GET /api/v1/repositories/{repo_id}/activity` — Current indexed commit, sync history, webhook endpoint guide (never exposes webhook secret).
- `POST /api/v1/repositories/{repo_id}/sync/check` — Query GitHub for remote branch head commits vs active snapshot.
- `POST /api/v1/repositories/{repo_id}/sync` — Enqueue incremental delta sync (`202 Accepted`).
- `GET /api/v1/repositories/{repo_id}/sync/status` — Latest sync job status and active snapshot stats.
- `GET /api/v1/repositories/{repo_id}/sync/history` — Chronological incremental sync audit log.
- `GET /api/v1/repositories/{repo_id}/sync/events/{sync_event_id}` — Detailed status, changed files, and reuse statistics for one sync event.
- `GET /api/v1/repositories/{repo_id}/commits/compare` — Compare commits between indexed snapshot and remote HEAD.
- `POST /api/v1/webhooks/github` — GitHub `push` webhook receiver enforcing HMAC `X-Hub-Signature-256` validation and `X-GitHub-Delivery` replay protection (`202 Accepted`).

## GitHub Contribution Assistant, MCP & Sandbox Testing
- `GET /api/v1/mcp/capabilities` — Configured GitHub MCP mode and allowlisted tool list.
- `GET /api/v1/repositories/{repo_id}/contributions` — List contribution sessions for a repository.
- `POST /api/v1/repositories/{repo_id}/contributions/analyze-issue` — Parse pasted issue text or GitHub issue URL/number and extract investigation hints.
- `GET /api/v1/repositories/{repo_id}/contributions/{contribution_id}` — Retrieve session state, patch preview, test reports, proposals, and action logs.
- `POST /api/v1/repositories/{repo_id}/contributions/{contribution_id}/investigate` — Map issue to relevant repository files, symbols, and impact blast radius.
- `POST /api/v1/repositories/{repo_id}/contributions/{contribution_id}/patch` — Generate unified diff proposal grounded in investigated files.
- `POST /api/v1/repositories/{repo_id}/contributions/{contribution_id}/patch/reject` — Reject or discard proposed patch.
- `GET /api/v1/repositories/{repo_id}/tests/preview` — Detect available project build profiles and preview allowlisted test command.
- `POST /api/v1/repositories/{repo_id}/contributions/{contribution_id}/tests/run` — Execute allowlisted tests inside an isolated temporary checkout with optional proposed patch.
- `POST /api/v1/repositories/{repo_id}/contributions/{contribution_id}/proposals` — Draft a GitHub write proposal (`PENDING_APPROVAL`).
- `POST /api/v1/repositories/{repo_id}/proposals/{proposal_id}/approve` — Explicitly approve a GitHub write proposal.
- `POST /api/v1/repositories/{repo_id}/proposals/{proposal_id}/reject` — Reject a GitHub write proposal.
- `POST /api/v1/repositories/{repo_id}/proposals/{proposal_id}/execute` — Execute an `APPROVED` GitHub action via MCP client and log audit entry.
- `GET /api/v1/repositories/{repo_id}/actions/logs` — Audit trail of all proposed, approved, rejected, and executed GitHub actions.

## Benchmarks
- `GET /api/v1/benchmarks/questions` — List stored evaluation questions.
- `POST /api/v1/benchmarks/questions` — Add custom benchmark evaluation question.
- `POST /api/v1/benchmarks/seed` — Idempotently seed `benchmark/questions.json` into PostgreSQL.
- `POST /api/v1/benchmarks/run` — Run `BM25` / `VECTOR` / `HYBRID_RRF` benchmark suite computing `Recall@5`, `Recall@10`, `MRR`, and latency.
- `GET /api/v1/benchmarks/results` — Historical benchmark evaluation runs.
