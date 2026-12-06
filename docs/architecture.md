# CogniCode Architecture

CogniCode separates code intelligence into cleanly decoupled backend services over PostgreSQL 16 + `pgvector` and a React 19 single-page frontend.

## High-Level Data Flow

```mermaid
flowchart LR
    UI["React 19 Frontend (Vite / Nginx)"] -->|"/api/v1/*"| API["FastAPI Router Layer"]
    API --> ING["Ingestion Pipeline (URL Guard + Secret Scanner + Tree-sitter)"]
    API --> RET["Hybrid Retriever (BM25 + pgvector RRF)"]
    API --> RAG["RAG Service + Citation Verifier"]
    API --> ARCH["Architecture Graph & Impact BFS"]
    API --> SYNC["Incremental Sync + HMAC Webhooks"]
    API --> CONTRIB["Contribution Assistant (GitHub MCP + Sandbox Runner)"]
    ING & RET & RAG & ARCH & SYNC & CONTRIB --> DB[("PostgreSQL 16 + pgvector (15 Tables)")]
```

## Subsystems

1. **Ingestion & Snapshot Persistence (`app/ingestion/`, `app/parsing/`, `app/chunking/`):**
   - Validates GitHub URLs (`url_validator.py`) against allowed hosts and blocks private/loopback IP ranges.
   - Shallow-clones inside temporary storage (`git_cloner.py`), filters binaries/oversized/secret files (`file_discovery.py`, `secret_scanner.py`), parses AST symbols and dependency edges (`python`, `java`, `javascript`, `typescript`), creates token-bounded code chunks (`ast_chunker.py`), and persists an immutable `RepositoryVersion`.
2. **Hybrid Retrieval (`app/retrieval/`, `app/embeddings/`):**
   - `bm25_retriever.py` builds a normalized in-memory BM25 index per `version_id` (invalidated atomically on incremental sync).
   - `vector_retriever.py` executes cosine distance queries over `pgvector` `vector(1536)` strictly scoped by `version_id`.
   - `hybrid_rrf.py` fuses rankings with Reciprocal Rank Fusion (`rrf_k=60`) and transparently falls back to BM25 if embeddings are unavailable.
3. **Evidence Verification (`app/rag/`, `app/verification/`):**
   - Prompt builder marks code excerpts inside `<repository_evidence>` as untrusted data.
   - `citation_verifier.py` checks every cited `file_path`, line range, and quoted snippet against PostgreSQL `indexed_files` rows, downgrades ungrounded claims to `INSUFFICIENT_EVIDENCE`, and verifies abstention behavior.
4. **Architecture & Impact Analysis (`app/architecture/`, `app/impact_analysis/`):**
   - `graph_builder.py` aggregates AST symbols and deduplicated dependency edges into layered nodes (`CONTROLLER`, `SERVICE`, `REPOSITORY`, `ENTITY`, `INTERFACE`, `CLASS`, `TEST`, `MODULE`).
   - `analyzer.py` executes cycle-safe reverse-edge BFS to separate `DIRECT` dependents (depth 1), `INDIRECT` transitive impacts (depth >= 2), `TEST_VERIFIED` edge-linked tests, and `TEST_INFERRED` naming candidates.
5. **Incremental Synchronization (`app/sync/`):**
   - `service.py` serializes sync jobs per repository using async locks, diffs commits (`added`, `modified`, `deleted`, `renamed`), clones updated trees into a new snapshot version, re-parses ONLY changed/renamed paths, copies unchanged files/symbols/chunks/embeddings by `content_hash`, and swaps `repository.active_version_id` transactionally.
   - `webhook.py` validates GitHub `X-Hub-Signature-256` HMAC headers and ignores duplicate `X-GitHub-Delivery` IDs.
6. **GitHub Contribution Assistant (`app/mcp/`, `app/contribution/`):**
   - `github_mcp_server.py` / `client.py` expose allowlisted read/write GitHub capabilities through MCP interfaces.
   - `issue_analyzer.py`, `investigator.py`, and `patch_generator.py` inspect issues, trace impacted code, and build unified diff proposals without mutating remote branches.
   - `test_runner.py` creates disposable git worktree clones, strips sensitive environment variables, runs strict allowlisted commands (`maven_test`, `gradle_test`, `pytest`, `npm_test`, etc.), and classifies failures accurately.
   - `action_executor.py` blocks all remote GitHub writes until a human transitions a proposal to `APPROVED`.

## PostgreSQL Schema (`15` Tables across Alembic `001`–`006`)

| Domain | Tables |
|---|---|
| Repository & Snapshots | `repositories`, `repository_versions` |
| AST & Retrieval Index | `indexed_files`, `symbols`, `dependencies`, `code_chunks`, `embeddings` |
| Evidence Chat | `conversations`, `messages` |
| Evaluation | `benchmark_questions`, `benchmark_results` |
| Synchronization | `repository_sync_events` |
| Contributions & MCP | `contribution_sessions`, `github_action_proposals`, `github_action_logs` |
