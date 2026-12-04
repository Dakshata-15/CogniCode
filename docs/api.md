# CogniCode API Reference (Phase 1)

Base prefix: `/api/v1`

- `GET /api/v1/health` — Returns service, PostgreSQL connectivity, and `pgvector` extension status.
- `GET /api/v1/settings` — Returns non-secret runtime limits and credential readiness flags.
- `POST /api/v1/repositories` — Validates an HTTPS `github.com/{owner}/{repo}` URL and registers an initial `QUEUED` snapshot.
- `GET /api/v1/repositories` — Lists registered repositories and latest snapshot status.
- `GET /api/v1/repositories/{repo_id}` — Returns details for a specific repository.
- `DELETE /api/v1/repositories/{repo_id}` — Removes a repository and its snapshots.
