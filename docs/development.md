# Development Guide

## Port Allocation
- Frontend (Vite dev server): `http://localhost:5173` (proxies `/api/*` to `http://127.0.0.1:8000`)
- Backend (FastAPI): `http://127.0.0.1:8000` (Swagger UI at `/docs`, health probe at `/api/v1/health`)
- PostgreSQL + `pgvector` (Docker): `localhost:5433` (mapped from container port `5432`)

## Database & Migrations
Start PostgreSQL + `pgvector` from the repository root:
```powershell
docker compose up -d
```
Run Alembic migrations from `backend/`:
```powershell
.\.venv\Scripts\python.exe -m alembic upgrade head
```

## Running Tests

### Backend Test Suite (`pytest`)
From the repository root:
```powershell
backend\.venv\Scripts\pytest.exe backend\tests -v
```
Tests requiring PostgreSQL automatically verify database connectivity and `pgvector` availability cleanly in isolated per-test repositories that are deleted in `finally` blocks.

### Frontend Typecheck & Production Build
From `frontend/`:
```powershell
npx tsc --noEmit
npm run build
```

## Reproducible Phase 8 Evaluation Suite
To run the full evaluation and performance benchmark suite against live PostgreSQL + `pgvector` and the configured LLM provider:
```powershell
backend\.venv\Scripts\python.exe benchmark\run_phase8_eval.py
```
Outputs are written to `benchmark/results/phase8-evaluation.json` and cover:
1. Live `spring-projects/spring-petclinic` 22-question BM25 evaluation (`Recall@5`, `Recall@10`, `MRR`, cold/warm latency).
2. Controlled 8-file BM25 vs `pgvector` vs Hybrid RRF (`k=60`) comparison.
3. Deterministic citation verifier (`100%` invalid rejection) + live Gemini RAG citation validity & out-of-scope abstention probes.
4. Live `spring-petclinic` architecture graph & reverse-dependency impact accuracy and latency.
5. Controlled 48-file incremental sync vs full ingestion benchmark and 10-way concurrent API request benchmark.
