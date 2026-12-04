# Development Guide

## Port Allocation
- Frontend (Vite): `http://localhost:5173` (proxies `/api/*` to `http://127.0.0.1:8000`)
- Backend (FastAPI): `http://127.0.0.1:8000` (Swagger docs at `/docs`)
- PostgreSQL + `pgvector` (Docker): `localhost:5433` (mapped from container `5432` to avoid conflicts with local PostgreSQL installations on `5432`)

## Alembic Migrations
Run from `backend/`:
```powershell
.\.venv\Scripts\python.exe -m alembic upgrade head
```
