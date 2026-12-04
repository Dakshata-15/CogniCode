# CogniCode Architecture

CogniCode is built as a modular monolith:
- **Frontend:** React + Vite + TypeScript + Tailwind CSS + React Router (`prism-react-renderer` for syntax-highlighted source viewing; React Flow in Phase 5).
- **Backend:** Single FastAPI application (`backend/app/`) with modular domain packages:
  - `ingestion/`: GitHub URL validation, REST metadata client, safe shallow `git clone` (`core.hooksPath=/dev/null`), `.gitignore` & binary/size filtering, secret scanning, and async background pipeline (`QUEUED -> CLONING -> DISCOVERING_FILES -> PARSING -> INDEXING -> COMPLETED / FAILED`).
  - `parsing/`: Tree-sitter AST parsers for Python, Java (with Spring Boot annotations & DI extraction), JavaScript, and TypeScript/TSX, plus intra-repo dependency target resolution.
  - `chunking/`: AST-boundary code chunker with line-window splitting and fallback chunking.
- **Database:** Single PostgreSQL 16 instance with `pgvector` (`hnsw` cosine index) and strict `(repository_id, repository_version_id)` snapshot isolation.
