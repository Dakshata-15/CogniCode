# CogniCode Architecture

CogniCode is built as a modular monolith:
- **Frontend:** React + Vite + TypeScript + Tailwind CSS + React Router (`prism-react-renderer` for syntax-highlighted source viewing; `@xyflow/react` + `@dagrejs/dagre` for interactive architecture visualization).
- **Backend:** Single FastAPI application (`backend/app/`) with modular domain packages:
  - `ingestion/`: GitHub URL validation, REST metadata & commit/compare client, safe shallow `git clone` (`core.hooksPath=/dev/null`), `.gitignore` & binary/size filtering, secret scanning, shared symbol/dependency/chunk persistence, and async background pipeline.
  - `parsing/`: Tree-sitter AST parsers for Python, Java (with Spring Boot annotations, DI, and package-scoped type-reference extraction), JavaScript, and TypeScript/TSX, plus package- and import-aware intra-repo dependency target resolution.
  - `chunking/`: AST-boundary code chunker with line-window splitting and fallback chunking.
  - `embeddings/`: Batched OpenAI `text-embedding-3-small` (`1536`-dim) client with exponential backoff retries and `content_hash` deduplication.
  - `retrieval/`: Code-aware camelCase/snake_case tokenizer, snapshot-scoped `BM25Okapi` index, PostgreSQL `pgvector` cosine similarity search, and Reciprocal Rank Fusion (`rrf_k=60`).
  - `rag/`: Configurable `LLMProvider` abstraction (`OpenAICompatibleLLMProvider` supporting OpenAI and Gemini's OpenAI-compatible endpoint), untrusted-code XML prompt fencing, structured claim/citation output, and conversation orchestration.
  - `verification/`: Independent post-generation citation verifier checking file existence, line range bounds, retrieved-chunk overlap, snippet fidelity, and claim support.
  - `architecture/`: Service-layer directed dependency graph builder deduplicating edges, preserving evidence line references, bounding large graphs, and distinguishing `VERIFIED_STATIC` vs `INFERRED` relationships.
  - `impact_analysis/`: Cycle-safe BFS reverse-dependency traversal separating depth-1 direct dependents from transitive downstream impacts, related tests, dependency path explanations, and static-analysis limitations.
  - `sync/`: Repository update detection, SHA-256 + GitHub compare diff classification (`added`, `modified`, `deleted`, `renamed`), transaction-safe incremental indexing reusing unchanged symbols/chunks/embeddings and pruning deleted artifacts from new active snapshots, and constant-time HMAC SHA-256 GitHub push webhook validation with delivery ID deduplication.
  - `mcp/`: Official `mcp` SDK client/server architecture supporting in-process `MCPServer`, external `stdio`, and Streamable HTTP transports with strict tool allowlisting (`get_issue`, `get_issue_comments`, `create_branch`, `push_files`, `create_pull_request`), capability discovery, and protected-branch/secret guards.
  - `contribution/`: Modular issue-to-PR pipeline (`issue_analyzer`, `investigator`, `patch_generator`, `test_runner`, `action_executor`) enforcing untrusted-input XML fencing, independent citation verification, path-traversal/secret patch validation, allowlisted sandbox test execution, explicit human approval gates (`GithubActionProposal`), and immutable audit logging (`GithubActionLog`).
  - `evaluation/`: Deterministic `Recall@5`, `MRR`, and latency benchmark runner persisted in PostgreSQL.
- **Database:** Single PostgreSQL 16 instance with `pgvector` (`hnsw` cosine index) and strict `(repository_id, repository_version_id)` snapshot isolation.
