# CogniCode

> **Understand Code. Connect Logic. Navigate Complexity.**

CogniCode is an AI-powered repository intelligence and developer onboarding platform. It analyzes GitHub repositories via AST parsing, retrieves relevant code with hybrid BM25 + pgvector RAG, verifies every citation independently, visualizes system architecture and change impact, tracks repository updates incrementally, and performs human-approved GitHub operations through MCP.

## Current Milestone: Phase 3 – Hybrid Code Retrieval & Benchmark v1

- **Phase 1 (Foundation):** FastAPI + PostgreSQL/pgvector (`docker-compose.yml`), Alembic migrations (`001`–`003`), strict GitHub URL validation, and dark-first React/Vite developer UI.
- **Phase 2 (Ingestion & Explorer):** Async shallow Git cloning (`core.hooksPath=/dev/null`, timeout & size limits), `.gitignore` & secret exclusion, Tree-sitter AST parsing (Python, Java + Spring Boot annotations, JS, TS/TSX), AST-aware chunking, transactional DB persistence, and the **Repository Explorer** UI (`/explorer`).
- **Phase 3 (Hybrid Retrieval & Benchmark):** Code-aware `BM25Okapi` keyword retrieval, `1536`-dim OpenAI embeddings with `content_hash` reuse stored in `pgvector`, Reciprocal Rank Fusion (`RRF`), Explorer search mode integration, 22-question `spring-petclinic` benchmark dataset (`benchmark/questions.json`), and **Benchmark & Evaluation** dashboard (`/benchmarks`).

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
