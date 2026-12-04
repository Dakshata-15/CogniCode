# CogniCode Architecture

CogniCode is built as a modular monolith:
- **Frontend:** React + Vite + TypeScript + Tailwind CSS + React Router (+ React Flow in Phase 5).
- **Backend:** Single FastAPI application (`backend/app/`) with domain packages for ingestion, Tree-sitter parsing, AST chunking, embeddings, hybrid retrieval, citation verification, architecture graphs, impact analysis, incremental sync, MCP tools, and benchmarking.
- **Database:** Single PostgreSQL 16 instance with `pgvector` (`hnsw` cosine index) and strict `(repository_id, repository_version_id)` snapshot isolation.
