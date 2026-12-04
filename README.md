# CogniCode

> **Understand Code. Connect Logic. Navigate Complexity.**

CogniCode is an AI-powered repository intelligence and developer onboarding platform. It analyzes GitHub repositories via AST parsing, retrieves relevant code with hybrid BM25 + pgvector RAG, verifies every citation independently, visualizes system architecture and change impact, tracks repository updates incrementally, and performs human-approved GitHub operations through MCP.

## Current Milestone: Phase 1 – Foundation

- FastAPI backend (`backend/`) with strict GitHub URL validation, PostgreSQL + `pgvector` SQLAlchemy models, Alembic initial migration (`001_initial_schema.py`), health & sanitized settings endpoints, and repository registration API.
- React + Vite + TypeScript + Tailwind CSS frontend (`frontend/`) with dark/light theme support, 10-section navigation shell, Dashboard, Repositories import/management page, and Settings view.
- Docker Compose setup (`docker-compose.yml`) running `pgvector/pgvector:pg16` on host port `5433`.

## Quick Start (Local Development)

### 1. Start PostgreSQL + pgvector
```powershell
docker compose up -d
```
Ensure Docker Desktop is running. The database listens on `localhost:5433` (`cognicode` / `cognicode_dev_password` / DB `cognicode`).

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

### 4. Run Tests & Typechecks
```powershell
backend\.venv\Scripts\pytest.exe backend\tests -v
cd frontend; npm run build
```
