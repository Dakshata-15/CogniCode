# CogniCode API Reference

Base prefix: `/api/v1`

## Health & Settings
- `GET /api/v1/health` — Returns service, PostgreSQL connectivity, and `pgvector` extension status.
- `GET /api/v1/settings` — Returns non-secret runtime limits and credential readiness flags.

## Repositories & Ingestion (Phases 1–2)
- `POST /api/v1/repositories` — Validates an HTTPS `github.com/{owner}/{repo}` URL, creates an initial `QUEUED` snapshot, and schedules background Git cloning + Tree-sitter AST ingestion.
- `GET /api/v1/repositories` — Lists registered repositories with latest snapshot status, progress, languages, and stats.
- `GET /api/v1/repositories/{repo_id}` — Returns details for a specific repository.
- `POST /api/v1/repositories/{repo_id}/reingest` — Queues a fresh ingestion snapshot (`202 Accepted`).
- `DELETE /api/v1/repositories/{repo_id}` — Removes a repository and cascading snapshots.

## Repository Explorer (Phase 2)
- `GET /api/v1/repositories/{repo_id}/tree` — Returns the filtered folder/file tree for the active snapshot.
- `GET /api/v1/repositories/{repo_id}/files?path=...` — Returns file source, metadata, extracted AST symbols, and static dependencies.
- `GET /api/v1/repositories/{repo_id}/search?q=...` — Searches indexed file paths and extracted AST symbols.
