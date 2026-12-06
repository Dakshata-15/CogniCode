# Production Deployment Guide

CogniCode includes container build definitions and a full-stack production Compose specification at the repository root.

## Container Artifacts
- `backend/Dockerfile` — Python 3.12 non-root (`cognicode`) FastAPI container installing `git` + requirements, running `alembic upgrade head` on startup before `uvicorn` workers, and defining a container `HEALTHCHECK` on `/api/v1/health`.
- `frontend/Dockerfile` — Multi-stage Node 22 Vite builder copied into `nginx:1.27-alpine`.
- `frontend/nginx.conf` — Serves SPA assets with security response headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`), gzip compression, and `/api/` reverse proxy to `backend:8000`.
- `docker-compose.prod.yml` — Orchestrates `postgres` (`pgvector/pgvector:pg16`), `backend`, and `frontend` with health checks and named volumes (`cognicode_pgdata_prod`, `cognicode_repos_prod`).

## Required Environment Variables

Create an untracked `.env` (or inject via your orchestrator/secrets manager):

```dotenv
POSTGRES_USER=cognicode
POSTGRES_PASSWORD=replace-with-strong-password
POSTGRES_DB=cognicode

CORS_ORIGINS=["https://your-cognicode-domain.example"]
EMBEDDING_PROVIDER=auto
OPENAI_API_KEY=replace-with-api-key
# Optional for OpenAI-compatible providers (e.g., Gemini):
# OPENAI_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/
OPENAI_CHAT_MODEL=gpt-4o-mini
OPENAI_EMBEDDING_MODEL=text-embedding-3-small
GEMINI_API_KEY=
GEMINI_EMBEDDING_MODEL=gemini-embedding-001

# Optional GitHub features:
GITHUB_TOKEN=
GITHUB_WEBHOOK_SECRET=
UVICORN_WORKERS=2
```

> **Security Note:** Do not set `CORS_ORIGINS=["*"]` in production. FastAPI automatically logs a security warning and disables `allow_credentials` if a wildcard origin is detected. Never commit `.env` or secret tokens to version control.

## Validate & Start Production Stack
```bash
# Validate rendered Compose config
POSTGRES_PASSWORD=replace-with-strong-password docker compose -f docker-compose.prod.yml config --quiet

# Build and start detached production containers
docker compose -f docker-compose.prod.yml up -d --build

# Check container health & backend readiness
docker compose -f docker-compose.prod.yml ps
curl -fsS http://127.0.0.1:8080/api/v1/health
```

## GitHub Webhook Production Notes
- Configure GitHub repository webhooks to send `push` events (`application/json`) to your public HTTPS endpoint:
  `https://<your-public-domain>/api/v1/webhooks/github`
- Ensure TLS termination preserves the `X-Hub-Signature-256` and `X-GitHub-Delivery` headers without modifying the raw request body, because HMAC validation hashes exact raw request bytes.
