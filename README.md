# CogniCode

> **Understand Code. Connect Logic. Navigate Complexity.**

CogniCode is an AI-powered repository intelligence and developer onboarding platform. It analyzes GitHub repositories via AST parsing, retrieves relevant code with hybrid BM25 + pgvector RAG, verifies every citation independently, visualizes system architecture and change impact, tracks repository updates incrementally, and performs human-approved GitHub operations through MCP.

## Current Milestone: Phase 7 – MCP-Powered GitHub Contribution Assistant

- **Phase 1 (Foundation):** FastAPI + PostgreSQL/pgvector (`docker-compose.yml`), Alembic migrations (`001`–`006`), strict GitHub URL validation, and dark-first React/Vite developer UI.
- **Phase 2 (Ingestion & Explorer):** Async shallow Git cloning (`core.hooksPath=/dev/null`, timeout & size limits), `.gitignore` & secret exclusion, Tree-sitter AST parsing (Python, Java + Spring Boot annotations, JS, TS/TSX), AST-aware chunking, transactional DB persistence, and the **Repository Explorer** UI (`/explorer`).
- **Phase 3 (Hybrid Retrieval & Benchmark):** Code-aware `BM25Okapi` keyword retrieval, `1536`-dim OpenAI embeddings with `content_hash` reuse stored in `pgvector`, Reciprocal Rank Fusion (`RRF`), 22-question `spring-petclinic` benchmark dataset, and **Benchmark & Evaluation** dashboard (`/benchmarks`).
- **Phase 4 (Evidence-Based AI Q&A):** Pluggable `LLMProvider` abstraction (OpenAI & Gemini OpenAI-compatible), prompt-injection-hardened RAG pipeline with BM25 fallback, independent `CitationVerifier`, repository-scoped conversations, and **AI Code Chat** UI (`/chat`).
- **Phase 5 (Architecture & Impact Analysis):** Interactive React Flow + Dagre **Architecture Explorer** (`/architecture`) with module/type/search filters, node inspector, and source navigation, plus cycle-safe BFS **Change Impact Analysis** (`/impact`) separating direct dependents, transitive downstream impact, and related tests.
- **Phase 6 (Incremental Update Tracking & Webhooks):** GitHub commit detection and diff comparison (`added`, `modified`, `deleted`, `renamed`), transaction-safe delta indexing that reprocesses only changed files and reuses unchanged chunks/embeddings, HMAC SHA-256 verified push webhook ingestion with `X-GitHub-Delivery` deduplication, manual **Check for Updates** / **Sync Now**, and the **Repository Activity** UI (`/activity`).
- **Phase 7 (MCP Contribution Assistant):** Official MCP SDK (`mcp`) GitHub client/server integration (`get_issue`, `get_issue_comments`, `create_branch`, `push_files`, `create_pull_request`), prompt-injection-fenced issue analysis, hybrid retrieval & citation-verified root-cause investigation, path-validated diff patch generation, allowlist-restricted sandbox test execution, explicit human approval/rejection & audit-logged GitHub write actions, and **Contribution Assistant** UI (`/contributions`).

## Quick Start (Local Development)

### 1. Start PostgreSQL + pgvector
```powershell
docker compose up -d
```

### 2. Configure & Run Backend
```powershell
cd backend
copy .env.example .env
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\uvicorn.exe app.main:app --reload --port 8000
```

### 3. Run Frontend
```powershell
cd frontend
npm run dev
```
Open `http://localhost:5173`.

### 4. Run Tests, Benchmark & Production Build
```powershell
backend\.venv\Scripts\pytest.exe backend\tests -v
backend\.venv\Scripts\python.exe benchmark\evaluation.py --repo-slug spring-projects/spring-petclinic
cd frontend; npm run build
```
