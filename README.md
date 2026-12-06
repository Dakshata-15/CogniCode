# CogniCode

**Understand Code. Connect Logic. Navigate Complexity.**

CogniCode is an AI-powered repository intelligence and developer onboarding platform built with **FastAPI**, **React 19**, and **PostgreSQL + pgvector**. It transforms unfamiliar GitHub codebases into structured architectural maps, evidence-verified code explanations, reverse-dependency change impact analyses, incrementally synchronized snapshots, and sandbox-validated contribution proposals.

---

## Problem & Solution

Onboarding onto a non-trivial codebase (multi-module Java/Spring, TypeScript, or Python services) is slow because static reading misses cross-file architecture, standard LLM chat hallucinates symbols or line numbers, full re-indexing wastes compute on every commit, and naive test runners risk executing untrusted repository scripts directly on host machines.

CogniCode solves this through five integrated layers:

1. **Snapshot-Isolated AST Indexing:** Shallow-clones public GitHub repositories with SSRF/URL validation and secret scanning, extracts AST symbols and dependency edges via Tree-sitter (Python, Java/Spring, JS/TS), chunks code cleanly, and persists immutable `repository_versions` in PostgreSQL.
2. **Hybrid Retrieval (`BM25` + `pgvector` RRF):** Combines rank-BM25 lexical search (exact identifiers and endpoints) with PostgreSQL `pgvector` cosine similarity using Reciprocal Rank Fusion (`rrf_k=60`), falling back transparently to BM25 when embeddings are unavailable.
3. **Citation-Verified RAG Chat:** Enforces prompt-injection isolation (`UNTRUSTED DATA` fencing), parses structured claims, verifies every cited file path, line range, and quoted snippet against indexed PostgreSQL files, and marks ungrounded claims as `INSUFFICIENT_EVIDENCE` (abstaining when repository evidence is missing).
4. **Architecture Graph & Change Impact Analysis:** Constructs deduplicated component dependency graphs (`CONTROLLER`, `SERVICE`, `REPOSITORY`, `ENTITY`, `TEST`, `MODULE`) and executes cycle-safe BFS reverse-dependency traversal to surface direct dependents, transitive downstream paths, and related tests.
5. **Incremental Sync & MCP Contribution Assistant:** Recomputes diffs across commits (`added`, `modified`, `deleted`, `renamed`), reuses unchanged files/chunks/embeddings, supports HMAC-SHA256 verified GitHub webhooks with replay deduplication, analyzes issues via an allowlisted GitHub MCP layer, executes unit tests inside disposable worktrees with allowlisted profiles, and blocks GitHub write actions behind explicit human approval.

---

## Tech Stack

- **Backend:** Python 3.12+/3.13, FastAPI, Pydantic v2, SQLAlchemy 2.0 (Async), Alembic, `asyncpg` + `psycopg`, `rank-bm25`, Tree-sitter (`python`, `java`, `javascript`, `typescript`), `httpx`, OpenAI-compatible SDK (`openai` / Gemini OpenAI endpoint), official `mcp` SDK.
- **Database:** PostgreSQL 16 with `pgvector` extension (`vector(1536)`).
- **Frontend:** React 19, TypeScript 5.7, Vite 6, Tailwind CSS 4, React Router 7, `@xyflow/react` + `@dagrejs/dagre`, `prism-react-renderer`, `lucide-react`.
- **Deployment:** Multi-stage Docker builds (`backend/Dockerfile`, `frontend/Dockerfile`), Nginx reverse proxy (`frontend/nginx.conf`), and `docker-compose.prod.yml`.

---

## Database Architecture

CogniCode uses **15 normalized PostgreSQL tables** (managed via Alembic migrations `001_initial_schema` through `006_phase7_contrib_assistant`) strictly isolated by `repository_id` and `version_id`:

- **Core Snapshots & Code Graph:** `repositories`, `repository_versions`, `indexed_files`, `symbols`, `dependencies`, `code_chunks`, `embeddings` (`vector(1536)`).
- **Grounded Q&A & Evaluation:** `conversations`, `messages` (storing structured claims, verification status, verified/rejected citations), `benchmark_questions`, `benchmark_results`.
- **Synchronization:** `repository_sync_events` (tracking `manual` / `webhook` triggers, delivery IDs for duplicate prevention, added/modified/deleted/renamed paths, reuse stats).
- **Contribution & MCP Audit Trail:** `contribution_sessions`, `github_action_proposals` (approval state machine), `github_action_logs`.

See [Architecture Guide](docs/architecture.md) for the complete system design and dataflow.

---

## Security Controls

- **GitHub URL / SSRF Guard:** Strict HTTPS GitHub host allowlist (`github.com` by default), private/loopback/link-local IP rejection, and credentialed URL blocking.
- **Path Traversal & SQL Protection:** AST/chunk file paths enforce canonical relative POSIX paths (`..`, `\`, `\x00`, drive letters, and symlinks outside checkout rejected with `400`); SQL `ILIKE` searches escape `%`, `_`, and `\`; all ORM queries use bound parameters (no dynamic SQL formatting).
- **Secret Scanning & Log Redaction:** Pre-persistence scanner skips `.env*`, keystores, PEM/private keys, and inline secrets (`ghp_`, `github_pat_`, `sk-`, `AKIA`, `AIza...` Google API keys); sync/test/MCP error logs redact credentials before DB persistence.
- **Prompt Injection Fencing:** Repository snippets are wrapped inside `<repository_evidence>` tags and explicitly marked as untrusted data.
- **HTTP Security Headers & CORS:** FastAPI middleware attaches `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, and `Permissions-Policy`, and disables `allow_credentials` if wildcard CORS origins are configured.
- **Webhook & Execution Safety:** Webhooks validate `X-Hub-Signature-256` with constant-time HMAC verification and deduplicate `X-GitHub-Delivery`; test execution uses disposable clones, sanitized environment variables, timeout enforcement, and strict command allowlists (`maven_test`, `gradle_test`, `pytest`, `npm_test`, etc.); GitHub writes (`create_branch`, `create_pull_request`, `post_comment`, etc.) require persisted `APPROVED` state.

---

## Measured Evaluation & Performance Results

All results below were measured directly against live PostgreSQL 16 + `pgvector` via [`benchmark/evaluation.py`](benchmark/evaluation.py) (saved in [`live-gemini-3modes.json`](benchmark/results/live-gemini-3modes.json)) and [`benchmark/run_phase8_eval.py`](benchmark/run_phase8_eval.py) (saved in [`phase8-evaluation.json`](benchmark/results/phase8-evaluation.json)). Controlled synthetic-vector fixture runs are reported separately from live repository runs.

### 1. Retrieval Quality & Latency

| Evaluation Scope | Mode | Recall@5 | Recall@10 | MRR | Latency | Status |
|---|---|---:|---:|---:|---:|---|
| **Live `spring-projects/spring-petclinic`** (`119` files, `531` chunks, `531` `gemini-embedding-001` vectors, `22` verified questions) | `BM25` | `0.8636` | `0.9091` | `0.7254` | `197.83 ms` cold / `2.97 ms` warm avg (`3.88 ms` p95) | Measured (Live) |
| **Live `spring-projects/spring-petclinic`** | `Vector` (`pgvector` + `gemini-embedding-001` `1536`-d) | **`0.9773`** | `0.9773` | **`0.9659`** | `1245.48 ms` avg (`1430.48 ms` p95) | Measured (Live) |
| **Live `spring-projects/spring-petclinic`** | `Hybrid RRF` (`k=60`) | `0.9545` | **`1.0000`** | `0.9255` | `1291.90 ms` avg (`1534.78 ms` p95) | Measured (Live) |
| **Controlled 8-File Fixture** (`6` mixed lexical & paraphrase queries, synthetic `1536`-d basis vectors) | `BM25` | `0.8333` | `0.8333` | `0.8333` | `1.99 ms` avg | Measured (Controlled Fixture) |
| **Controlled 8-File Fixture** | `Vector` (`pgvector`) | `0.6667` | `1.0000` | `0.7113` | `7.16 ms` avg | Measured (Controlled Fixture) |
| **Controlled 8-File Fixture** | `Hybrid RRF` (`k=60`) | **`1.0000`** | **`1.0000`** | **`0.8889`** | `4.03 ms` avg | Measured (Controlled Fixture) |

*(Standalone [`live-gemini-3modes.json`](benchmark/results/live-gemini-3modes.json) benchmark run recorded identical `Recall@5`/`Recall@10`/`MRR` with `11.23 ms` BM25, `1262.01 ms` Vector, and `1221.65 ms` Hybrid RRF average latency.)*

### 2. Citation Verification & Abstention

- **Deterministic Verifier (`4/4` adversarial cases):** Valid citations accepted (`1/1`), fabricated/out-of-bounds/unrelated citations rejected (`3/3`, `100%` rejection rate), missing-evidence abstention verified, ungrounded claims blocked.
- **Live Gemini (`gemini-2.5-flash` + live `Hybrid RRF` on `spring-petclinic`, `4` probes):**
  - Answerable citation validity rate: **`1.0000`** (`7/7` verified citations across both Petclinic questions, `0` rejected; average RAG latency `3927.59 ms`).
  - Abstention accuracy: **`1.0000`** (`4/4` probes matched expected behavior — both answerable questions returned `VERIFIED` and both out-of-scope probes returned `INSUFFICIENT_EVIDENCE`).

### 3. Architecture Graph & Change Impact Analysis (Live `spring-petclinic`)

- **Architecture Graph (`51` code nodes, `121` deduplicated edges, `12` modules):**
  - Load latency: `85.66 ms` cold (full graph) / `38.97 ms` filtered default view (`25` nodes, `50` edges).
  - Structural role classification accuracy: **`100%` (`8/8` checked components)** (`CONTROLLER`, `REPOSITORY`, `ENTITY`, `TEST`).
  - Expected Spring dependency edge recall: **`100%` (`7/7` checked edges)**.
- **Change Impact Analysis (`Owner.java` & `OwnerRepository.java`):**
  - `Owner.java` traversal latency: `47.12 ms` (`4` direct dependents, `6` related tests, `17` cycles handled safely via visited tracking, `100%` expected dependent recall).
  - `OwnerRepository.java` traversal latency: `43.77 ms` (`3` direct dependents).

### 4. Ingestion, Incremental Sync & API Concurrency

- **Controlled 48-File Local Git Repository (`C1 -> C2`: +1 added, 1 modified, 1 deleted, 46 unchanged):**
  - Full ingestion time: `1469.05 ms` | Incremental sync time: `1596.86 ms` (both include local Git clone overhead `~1s`).
  - **AST Re-parsing Avoided:** `46/48` files reused (**`95.8%` parsing skipped**), `2` files reprocessed, `0` stale deleted files left in active snapshot.
- **Database Health & 10-Way Concurrent API Requests (ASGI against live PostgreSQL):**
  - Health probe latency: `12.54 ms` (`pgvector` enabled).
  - `10/10` concurrent requests (`health`, `architecture`, `explorer/search`, `search/bm25`) returned `HTTP 200` in `343.84 ms` batch wall time (`237.45 ms` p50, `342.71 ms` p95/max).

---

## Local Quickstart

### Prerequisites
- Python `3.12+`, Node.js `20+` / `22+`, Docker Desktop (for PostgreSQL + `pgvector`), and `git`.

### 1. Start PostgreSQL + `pgvector`
```powershell
docker compose up -d
```
PostgreSQL listens on `localhost:5433` (see [`docs/development.md`](docs/development.md)).

### 2. Configure Backend & Run Migrations
```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
# Edit .env with your OPENAI_API_KEY (or Gemini OpenAI-compatible key/base_url) and optional GITHUB_TOKEN / GITHUB_WEBHOOK_SECRET
python -m alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

### 3. Start Frontend
```powershell
cd frontend
npm install
npm run dev
```
Open `http://localhost:5173`. API Swagger UI is at `http://127.0.0.1:8000/docs`.

---

## Production Docker Deployment

A full-stack containerized deployment stack is provided via [`docker-compose.prod.yml`](docker-compose.prod.yml), [`backend/Dockerfile`](backend/Dockerfile), [`frontend/Dockerfile`](frontend/Dockerfile), and [`frontend/nginx.conf`](frontend/nginx.conf). See [`docs/deployment.md`](docs/deployment.md) for required environment variables and startup verification steps.

---

## Known Limitations

- **Embedding Rate Limits on Free Tier:** Google Gemini Free Tier embedding quotas (`100` items/min and `30,000` tokens/min for `gemini-embedding-001`) are handled automatically via `<=20`-item / `20,000`-char batch slicing, `RetryInfo.retryDelay` backoff, and per-batch persistence with content-hash caching, so initial embedding of large repositories may take several minutes across quota windows.
- **Static Impact Analysis Scope:** Dependency extraction and reverse-dependency BFS operate statically on Tree-sitter ASTs (Python, Java/Spring, JS/TS); dynamic runtime wiring, reflection, and cross-service message queues are outside static scope.
- **Test Sandbox External Services:** Repositories whose integration test suites require Docker-in-Docker (e.g., Spring Boot Docker Compose Postgres integration tests) fail inside nested sandboxes when Docker daemon access is absent (`postgres` Spring integration tests require disabling or providing a live DB host).
- **MCP Live Execution Requires Token:** GitHub write execution via MCP remains dry-run / approval-gated unless `GITHUB_TOKEN` (and optional stdio/HTTP MCP server configuration) is supplied.

---

## Documentation

- [System Architecture](docs/architecture.md)
- [REST API Reference](docs/api.md)
- [Development & Testing Guide](docs/development.md)
- [Production Deployment Guide](docs/deployment.md)
