# CogniCode API Reference

Base prefix: `/api/v1`

## Health & Settings
- `GET /api/v1/health` — Returns service, PostgreSQL connectivity, and `pgvector` extension status.
- `GET /api/v1/settings` — Returns non-secret runtime limits and credential readiness flags.

## Repositories & Ingestion (Phases 1–2)
- `POST /api/v1/repositories` — Validates an HTTPS `github.com/{owner}/{repo}` URL, creates an initial `QUEUED` snapshot, and schedules background Git cloning + Tree-sitter AST ingestion (+ embeddings if `OPENAI_API_KEY` is configured).
- `GET /api/v1/repositories` — Lists registered repositories with latest snapshot status, progress, languages, and stats.
- `GET /api/v1/repositories/{repo_id}` — Returns details for a specific repository.
- `POST /api/v1/repositories/{repo_id}/reingest` — Queues a fresh ingestion snapshot (`202 Accepted`).
- `DELETE /api/v1/repositories/{repo_id}` — Removes a repository and cascading snapshots.

## Repository Explorer (Phase 2)
- `GET /api/v1/repositories/{repo_id}/tree` — Returns the filtered folder/file tree for the active snapshot.
- `GET /api/v1/repositories/{repo_id}/files?path=...` — Returns file source, metadata, extracted AST symbols, and static dependencies.
- `GET /api/v1/repositories/{repo_id}/search?q=...` — Searches indexed file paths and extracted AST symbols.

## Hybrid Retrieval & Embeddings (Phase 3)
- `POST /api/v1/repositories/{repo_id}/search/bm25` — Snapshot-scoped BM25 keyword retrieval over AST code chunks.
- `POST /api/v1/repositories/{repo_id}/search/vector` — Snapshot-scoped `pgvector` cosine similarity search (returns `503` if embeddings or `OPENAI_API_KEY` are unavailable).
- `POST /api/v1/repositories/{repo_id}/search/hybrid` — Combines BM25 and `pgvector` cosine search via Reciprocal Rank Fusion (RRF), with explicit `degraded_reason` when vector search is unavailable.
- `POST /api/v1/repositories/{repo_id}/embeddings/generate` — Generates `1536`-dim OpenAI embeddings for un-embedded chunks, reusing unchanged chunk hashes.

## Benchmarks & Evaluation (Phase 3)
- `GET /api/v1/benchmarks/questions` — Lists stored benchmark questions.
- `POST /api/v1/benchmarks/questions` — Adds a manually verified benchmark question.
- `POST /api/v1/benchmarks/seed` — Idempotently loads `benchmark/questions.json` into PostgreSQL.
- `POST /api/v1/benchmarks/run` — Runs retrieval evaluation (`BM25`, `VECTOR`, `HYBRID_RRF`), measuring Recall@5, MRR, and latency.
- `GET /api/v1/benchmarks/results` — Lists persisted benchmark evaluation runs.
