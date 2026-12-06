# CogniCode API Reference

Base prefix: `/api/v1`

## Health & Settings
- `GET /api/v1/health` — Returns service, PostgreSQL connectivity, and `pgvector` extension status.
- `GET /api/v1/settings` — Returns non-secret runtime limits and provider readiness flags (`llm_provider`, `llm_configured`, `openai_configured`).

## Repositories & Ingestion (Phases 1–2)
- `POST /api/v1/repositories` — Validates an HTTPS `github.com/{owner}/{repo}` URL, creates an initial `QUEUED` snapshot, and schedules background Git cloning + Tree-sitter AST ingestion.
- `GET /api/v1/repositories` — Lists registered repositories with latest snapshot status, progress, languages, and stats.
- `GET /api/v1/repositories/{repo_id}` — Returns details for a specific repository.
- `GET /api/v1/repositories/{repo_id}/versions` — Lists indexed snapshot versions for repository/version selection.
- `POST /api/v1/repositories/{repo_id}/reingest` — Queues a fresh ingestion snapshot (`202 Accepted`).
- `DELETE /api/v1/repositories/{repo_id}` — Removes a repository and cascading snapshots.

## Repository Explorer (Phase 2)
- `GET /api/v1/repositories/{repo_id}/tree` — Returns the filtered folder/file tree for the active snapshot.
- `GET /api/v1/repositories/{repo_id}/files?path=...` — Returns file source, metadata, extracted AST symbols, and static dependencies.
- `GET /api/v1/repositories/{repo_id}/search?q=...` — Searches indexed file paths and extracted AST symbols.

## Hybrid Retrieval & Embeddings (Phase 3)
- `POST /api/v1/repositories/{repo_id}/search/bm25` — Snapshot-scoped BM25 keyword retrieval over AST code chunks.
- `POST /api/v1/repositories/{repo_id}/search/vector` — Snapshot-scoped `pgvector` cosine similarity search (`503` if embeddings or API key are unavailable).
- `POST /api/v1/repositories/{repo_id}/search/hybrid` — Combines BM25 and `pgvector` cosine search via Reciprocal Rank Fusion (RRF), with explicit BM25 fallback diagnostics.
- `POST /api/v1/repositories/{repo_id}/embeddings/generate` — Generates `1536`-dim embeddings for un-embedded chunks, reusing unchanged chunk hashes.

## Benchmarks & Evaluation (Phase 3)
- `GET /api/v1/benchmarks/questions`, `POST /api/v1/benchmarks/questions`, `POST /api/v1/benchmarks/seed`, `POST /api/v1/benchmarks/run`, `GET /api/v1/benchmarks/results`

## AI Code Chat & Citation Verification (Phase 4)
- `GET /api/v1/repositories/{repo_id}/conversations` — Lists repository-scoped chat conversations.
- `POST /api/v1/repositories/{repo_id}/conversations` — Creates a conversation bound to the active snapshot.
- `GET /api/v1/repositories/{repo_id}/conversations/{conversation_id}/messages` — Returns conversation message history with verified citations and evidence status.
- `DELETE /api/v1/repositories/{repo_id}/conversations/{conversation_id}` — Deletes a conversation.
- `POST /api/v1/repositories/{repo_id}/conversations/{conversation_id}/ask` — Retrieves code chunks, invokes the configured `LLMProvider`, runs independent citation verification (`VERIFIED`, `PARTIALLY_VERIFIED`, `INSUFFICIENT_EVIDENCE`), and persists verified responses.

## Architecture Explorer & Change Impact Analysis (Phase 5)
- `GET /api/v1/repositories/{repo_id}/architecture` — Builds directed, deduplicated, bounded architecture nodes & edges with `version_id`, `module`, `node_type`, `search`, `include_tests`, `include_isolated`, and `limit` filters.
- `GET /api/v1/repositories/{repo_id}/architecture/nodes/{node_id}` — Returns full node metadata, AST symbols, and direct incoming/outgoing edges.
- `GET /api/v1/repositories/{repo_id}/architecture/nodes/{node_id}/dependencies` — Returns direct outgoing dependencies and direct incoming dependents for a node.
- `GET /api/v1/repositories/{repo_id}/components` — Lists indexed components & symbols for target selection in Impact Analysis.
- `POST /api/v1/repositories/{repo_id}/impact-analysis` — Runs cycle-safe BFS reverse-dependency analysis returning direct dependents, potential indirect downstream impacts, related tests (`TEST_VERIFIED` vs `TEST_INFERRED`), outgoing dependencies, summary stats, and static-analysis limitations.
- `GET /api/v1/repositories/{repo_id}/impact-analysis/paths?target_id=...&affected_id=...` — Returns bounded simple dependency paths between an affected node and target node.

## Repository Update Tracking, Sync & Webhooks (Phase 6)
- `GET /api/v1/repositories/{repo_id}/activity` — Returns latest remote/indexed commit SHAs, sync status/progress, synchronization history, and snapshot version timeline.
- `POST /api/v1/repositories/{repo_id}/sync/check` — Queries GitHub REST API for newer commits on the default branch and previews changed files (`added`, `modified`, `deleted`, `renamed`).
- `POST /api/v1/repositories/{repo_id}/sync` — Checks upstream HEAD and queues background incremental synchronization (`202 Accepted` when queued, `200 OK` when already up to date).
- `GET /api/v1/repositories/{repo_id}/sync/status` — Polls active synchronization progress and latest snapshot state.
- `GET /api/v1/repositories/{repo_id}/sync/history` — Lists `RepositorySyncEvent` history for the repository.
- `GET /api/v1/repositories/{repo_id}/sync/events/{sync_event_id}` — Returns file-level diffs and reuse statistics for a specific sync run.
- `GET /api/v1/repositories/{repo_id}/commits/compare?base=...&head=...` — Compares two commits via GitHub REST API.
- `POST /api/v1/webhooks/github` — Receives GitHub `push` webhooks secured with `X-Hub-Signature-256` HMAC SHA-256 verification and `X-GitHub-Delivery` deduplication, queuing background incremental sync.

## MCP Contribution Assistant & Approval Workflow (Phase 7)
- `GET /api/v1/mcp/capabilities` — Discovers configured GitHub MCP server tools and credential readiness.
- `GET /api/v1/repositories/{repo_id}/contributions` — Lists issue investigation and contribution workspaces.
- `POST /api/v1/repositories/{repo_id}/contributions/analyze-issue` — Fetches a GitHub issue via MCP and analyzes problem/expected/actual/constraints/ambiguities.
- `GET /api/v1/repositories/{repo_id}/contributions/{contribution_id}` — Returns full contribution workspace, proposals, and action logs.
- `POST /api/v1/repositories/{repo_id}/contributions/{contribution_id}/investigate` — Runs hybrid retrieval, impact analysis, citation verification, and root-cause/solution synthesis.
- `POST /api/v1/repositories/{repo_id}/contributions/{contribution_id}/patch` & `.../patch/reject` — Generates/validates file-by-file diffs (with path-traversal and secret rejection) or rejects proposed patches.
- `POST /api/v1/repositories/{repo_id}/contributions/{contribution_id}/tests/run` — Executes allowlisted test profiles inside a disposable sandbox clone.
- `POST /api/v1/repositories/{repo_id}/contributions/{contribution_id}/proposals` — Generates `PENDING_APPROVAL` GitHub action proposals (`CREATE_BRANCH`, `APPLY_PATCH`, `CREATE_COMMIT`, `CREATE_PR`).
- `POST /api/v1/repositories/{repo_id}/proposals/{proposal_id}/approve`, `.../reject`, `.../execute` — Explicit human approval workflow and audited MCP execution.
- `GET /api/v1/repositories/{repo_id}/actions/logs` — Returns immutable `GithubActionLog` audit records.
