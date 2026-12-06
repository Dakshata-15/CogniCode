# CogniCode – AI-Powered Repository Intelligence and Developer Onboarding Platform

**Understand Code. Connect Logic. Navigate Complexity.**

CogniCode is a full-stack repository intelligence and developer onboarding platform built with **FastAPI**, **React 19**, and **PostgreSQL 16 + pgvector**. It converts public GitHub repositories into versioned, AST-indexed engineering workspaces for evidence-verified code Q&A, interactive architecture exploration, reverse-dependency change impact analysis, incremental commit synchronization, and approval-gated contribution workflows.

> **Documentation:** [Architecture Guide](docs/architecture.md) · [REST API Reference](docs/api.md) · [Development Guide](docs/development.md) · [Container Setup](docs/deployment.md)

---

## Project Overview

Engineering teams lose significant time onboarding onto unfamiliar or multi-module repositories (such as Java/Spring Boot, TypeScript/React, or Python services). CogniCode provides a structured workspace that links source code, parsed AST symbols, component dependencies, and versioned snapshots so developers can understand system structure, evaluate change blast radius, and propose verified fixes safely.

---

## Problem Statement

- **Slow Static Onboarding:** Reading isolated files makes it hard to trace how controllers, services, repositories, entities, and tests connect across packages.
- **LLM Hallucinations:** Generic AI code assistants often invent symbol names, cite incorrect line numbers, or answer confidently when repository evidence is absent.
- **Change-Risk Blind Spots:** Before modifying shared classes or APIs, engineers lack fast visibility into direct dependents, transitive downstream callers, and relevant tests.
- **Expensive Re-Indexing:** Re-parsing and re-embedding entire repositories on every commit wastes compute and exhausts embedding API quotas.
- **Unsafe Contribution Automation:** Running repository build commands directly on a host creates command-injection exposure, and automated GitHub writes without human review risk unwanted branch/PR mutations.

---

## Proposed Solution

CogniCode combines deterministic static analysis with verifiable retrieval and explicit safety boundaries:

1. **Snapshot-Isolated AST Ingestion:** Shallow-clones validated public GitHub repositories, filters binaries and secrets, parses source files with Tree-sitter, chunks code along symbol boundaries, and persists immutable `repository_versions` in PostgreSQL.
2. **Hybrid Retrieval (`BM25` + `pgvector` RRF):** Pairs lexical `rank-bm25` search with semantic `pgvector` cosine similarity via Reciprocal Rank Fusion (`rrf_k=60`), degrading cleanly to BM25 when embeddings are unavailable.
3. **Citation-Verified RAG:** Separates retrieved snippets inside `<repository_evidence>` tags and independently verifies every cited file, line range, and quoted snippet against PostgreSQL before returning an answer—abstaining (`INSUFFICIENT_EVIDENCE`) when evidence is insufficient.
4. **Architecture Graph & Impact BFS:** Builds layered component graphs (`@xyflow/react` + `@dagrejs/dagre`) and performs cycle-safe reverse-dependency BFS traversal to report direct dependents, transitive paths, and related tests.
5. **Incremental Sync & Approval-Gated MCP Contributions:** Re-indexes only changed/renamed files across commits while reusing unchanged embeddings, executes allowlisted test suites inside disposable clones, and requires explicit human approval before any GitHub write action.

---

## Key Features

- **Repository Explorer:** Import public GitHub URLs, browse indexed file trees, view syntax-highlighted source files (`prism-react-renderer`), inspect AST symbols (`class`, `interface`, `method`, `function`), and search files/symbols via escaped SQL `ILIKE`.
- **Evidence-Verified AI Code Chat:** Ask repository-scoped questions with claim-level citation verification (`verified_citations` vs. `rejected_citations`) and automatic abstention when repository evidence does not support an answer.
- **Interactive Architecture Explorer:** Inspect component nodes (`CONTROLLER`, `SERVICE`, `REPOSITORY`, `ENTITY`, `INTERFACE`, `CLASS`, `TEST`, `MODULE`) and deduplicated dependency edges (`INJECTS`, `EXTENDS`, `IMPLEMENTS`, `IMPORT`, `CALL`, `HTTP_ROUTE`, `DATA_ACCESS`, `TYPE_REFERENCE`) with module, type, search, and test filters.
- **Change Impact Analysis:** Run reverse-dependency BFS from any file or symbol to inspect Direct Dependents (`depth = 1`), Indirect Impacts (`depth >= 2`), Verified Tests (`TEST_VERIFIED`), and Inferred Test Candidates (`TEST_INFERRED`), alongside explicit static-analysis limitations.
- **Incremental Sync & GitHub Webhooks:** Detect commit diffs (`added`, `modified`, `deleted`, `renamed`), reuse unchanged files/chunks/embeddings by `content_hash`, check remote branches manually, or process HMAC-SHA256 verified `push` webhooks with `X-GitHub-Delivery` replay protection.
- **Contribution Assistant & Sandbox Runner:** Analyze GitHub issues via MCP (returning HTTP `422` when a Pull Request is passed instead of an Issue), generate validated unified diffs, execute allowlisted test profiles (`maven_test`, `gradle_test`, `pytest`, `npm_test`, etc.) in disposable clones, and block GitHub writes without human approval.
- **Benchmark & Evaluation Runner:** Evaluate `BM25`, `Vector`, and `Hybrid RRF` on `Recall@5`, `Recall@10`, `MRR`, and latency while reporting quota states (`COMPLETED`, `SKIPPED_QUOTA`, `DEGRADED`, `FAILED`) without fabricating semantic scores from BM25 fallbacks.

---

## System Architecture

```mermaid
flowchart LR
    USER["Developer Browser"] --> FE["React 19 + TypeScript SPA (Vite / Nginx)"]
    FE -->|"/api/v1/*"| API["FastAPI Backend Application"]

    subgraph CoreServices["Backend Intelligence Services"]
        direction TB
        ING["Ingestion & AST Pipeline (Clone + Secret Scan + Tree-sitter + Chunker)"]
        EMB["Embedding Service (Gemini / OpenAI + Content-Hash Reuse)"]
        RET["Hybrid Retriever (BM25 + pgvector + RRF k=60)"]
        RAG["RAG Service & Citation Verifier"]
        GRAPH["Architecture Graph & Impact BFS"]
        SYNC["Incremental Sync & HMAC Webhooks"]
        CONTRIB["Contribution Assistant (MCP + Sandbox Runner + Approval Gate)"]
    end

    API --> ING
    API --> EMB
    API --> RET
    API --> RAG
    API --> GRAPH
    API --> SYNC
    API --> CONTRIB

    ING --> DB[("PostgreSQL 16 + pgvector (15 Tables)")]
    EMB --> DB
    RET --> DB
    RAG --> DB
    GRAPH --> DB
    SYNC --> DB
    CONTRIB --> DB

    EMB -.->|"HTTPS"| AIAPI["Gemini / OpenAI APIs"]
    RAG -.->|"HTTPS"| AIAPI
    CONTRIB -.->|"MCP (builtin / stdio / remote_http)"| GH["GitHub REST API"]
    CONTRIB --> SANDBOX["Disposable Git Clone + Allowlisted Test Runner"]
```

---

## Technology Stack

| Layer | Technologies |
|---|---|
| **Frontend** | React 19, TypeScript 5.7, Vite 6, Tailwind CSS 4, React Router 7, `@xyflow/react`, `@dagrejs/dagre`, `prism-react-renderer`, `lucide-react` |
| **Backend** | Python 3.12+/3.13, FastAPI, Pydantic v2, `pydantic-settings`, SQLAlchemy 2.0 (Async), Alembic, `asyncpg`, `psycopg[binary]`, `httpx`, `rank-bm25`, Tree-sitter (`python`, `java`, `javascript`, `typescript`), `pathspec`, official `mcp` SDK (`>=2.0.0`) |
| **Database** | PostgreSQL 16 (`pgvector/pgvector:pg16`), `pgvector` (`vector(1536)`), 15 normalized tables across Alembic migrations `001`–`006` |
| **AI & Retrieval** | Google Gemini REST Embeddings (`gemini-embedding-001`, 1536-d normalized), OpenAI-compatible chat/embedding providers (`gpt-4o-mini`, `text-embedding-3-small`, or Gemini OpenAI-compatible `gemini-2.5-flash`), Reciprocal Rank Fusion (`rrf_k=60`), deterministic claim/citation verifier |
| **Infrastructure** | Docker & Docker Compose ([`docker-compose.yml`](docker-compose.yml), [`docker-compose.prod.yml`](docker-compose.prod.yml)), non-root [`backend/Dockerfile`](backend/Dockerfile), multi-stage Node 22 + Nginx (`nginx:1.27-alpine`) [`frontend/Dockerfile`](frontend/Dockerfile) + [`frontend/nginx.conf`](frontend/nginx.conf), Pytest + `pytest-asyncio` |

---

## Detailed Workflow

1. **GitHub Repository Ingestion:** [`backend/app/ingestion/url_validator.py`](backend/app/ingestion/url_validator.py) allows only HTTPS URLs on configured hosts (`ALLOWED_GITHUB_HOSTS`) and blocks private, loopback, link-local, or credentialed URLs. [`backend/app/ingestion/git_cloner.py`](backend/app/ingestion/git_cloner.py) shallow-clones repositories under size/timeout bounds (`MAX_REPO_SIZE_MB=100`, `CLONE_TIMEOUT_SECONDS=120`). [`backend/app/ingestion/file_discovery.py`](backend/app/ingestion/file_discovery.py) and [`backend/app/ingestion/secret_scanner.py`](backend/app/ingestion/secret_scanner.py) skip binaries, oversized files (`MAX_FILE_SIZE_BYTES=524288`), `.env*`/keystores, and detected secrets before storage.
2. **Tree-sitter AST Parsing:** [`backend/app/parsing/registry.py`](backend/app/parsing/registry.py) parses `python`, `java` (including Spring annotations), `javascript`, and `typescript` files to extract classes, interfaces, methods, functions, and intra-repository dependency edges.
3. **Code Chunking:** [`backend/app/chunking/ast_chunker.py`](backend/app/chunking/ast_chunker.py) creates AST-aligned chunks with exact 1-based line ranges, splitting large blocks into bounded windows (`max_lines=120`, `max_chars=3200`, `overlap_lines=10`).
4. **Gemini Embeddings (`1536`-d):** [`backend/app/embeddings/gemini_embedder.py`](backend/app/embeddings/gemini_embedder.py) (alongside [`backend/app/embeddings/openai_embedder.py`](backend/app/embeddings/openai_embedder.py)) sends bounded batches (`<= 20` requests and `<= 20,000` chars per batch), applies L2 normalization to `1536` dimensions to match PostgreSQL `vector(1536)`, honors server retry headers on `429` responses, and reuses stored embeddings by `content_hash` across incremental syncs.
5. **BM25 and `pgvector` Retrieval:**
   - **BM25 ([`backend/app/retrieval/bm25_retriever.py`](backend/app/retrieval/bm25_retriever.py)):** Tokenizes `camelCase`/`snake_case` identifiers and scores chunks scoped to `repository_id` and `version_id` (invalidated on incremental sync).
   - **Vector ([`backend/app/retrieval/vector_retriever.py`](backend/app/retrieval/vector_retriever.py)):** Executes cosine-distance queries over `pgvector` strictly scoped to `repository_id` and `version_id`.
6. **Reciprocal Rank Fusion ([`backend/app/retrieval/hybrid_rrf.py`](backend/app/retrieval/hybrid_rrf.py)):** Combines ranked BM25 and `pgvector` candidates by `chunk_id` using `rrf_k=60`, falling back transparently to BM25 when query embeddings are unavailable (`allow_bm25_fallback=True`).
7. **LLM Answer Generation ([`backend/app/rag/prompt_builder.py`](backend/app/rag/prompt_builder.py)):** Wraps retrieved snippets inside `<repository_evidence>` delimiters marked explicitly as untrusted data and requests structured JSON claims with file paths, line ranges, and exact code quotes.
8. **Citation Verification ([`backend/app/verification/citation_verifier.py`](backend/app/verification/citation_verifier.py)):** Validates every cited path, line bound, quoted snippet similarity, and claim-token overlap against PostgreSQL `indexed_files`, strips ungrounded citations, and returns `INSUFFICIENT_EVIDENCE` when verified claims cannot support an answer.

---

## Architecture Visualization & Impact Analysis

- **Architecture Graph ([`backend/app/architecture/graph_builder.py`](backend/app/architecture/graph_builder.py)):** Consolidates parsed symbols and dependencies into typed component nodes and deduplicated edges with `evidence_lines`, rendered interactively in React using `@xyflow/react` and `@dagrejs/dagre`.
- **Reverse-Dependency Impact Analysis ([`backend/app/impact_analysis/analyzer.py`](backend/app/impact_analysis/analyzer.py)):** Runs cycle-safe reverse-edge BFS from a target file or symbol to classify:
  - **Direct Dependents (`depth = 1`)** with line-level edge reasons.
  - **Indirect Impacts (`depth >= 2`)** with inspectable dependency paths (`/impact-analysis/paths`).
  - **Related Tests** separated into graph-verified (`TEST_VERIFIED`) and naming-inferred (`TEST_INFERRED`) suites, accompanied by explicit static-analysis limitations.

---

## GitHub MCP Integration & Human Approval Workflow

CogniCode implements GitHub tooling via the official `mcp` SDK in [`backend/app/mcp/github_mcp_server.py`](backend/app/mcp/github_mcp_server.py) and [`backend/app/mcp/client.py`](backend/app/mcp/client.py) (`builtin`, external `stdio`, and `remote_http` modes):

1. **Issue Analysis & PR Rejection:** Parses issue references safely; supplying a Pull Request instead of an Issue triggers a clear MCP `ToolError` surfaced as HTTP `422`, while valid issues and upstream API failures preserve standard error semantics.
2. **Patch Generation & Validation ([`backend/app/contribution/patch_generator.py`](backend/app/contribution/patch_generator.py)):** Generates unified diffs and rejects path traversal, protected branch targets, or stale snapshot mismatches.
3. **Disposable Sandbox Testing ([`backend/app/contribution/test_runner.py`](backend/app/contribution/test_runner.py)):** Clones the snapshot into a temporary directory, scrubs sensitive host environment variables, applies the patch, executes strictly allowlisted commands mapped to the project build system (`maven_test` -> `./mvnw test` or `mvn test`, `gradle_test`, `pytest`, `npm_test`, etc.), and classifies outcomes (`TEST_FAILURE`, `ENVIRONMENT_ERROR`, `EXECUTION_ERROR`).
4. **Human Approval State Machine ([`backend/app/contribution/action_executor.py`](backend/app/contribution/action_executor.py)):** Remote write proposals (`create_branch`, `apply_patch`, `create_commit`, `create_pull_request`, `post_comment`) start as `PENDING_APPROVAL`. Execution is blocked (`UnauthorizedActionError`) until explicitly set to `APPROVED` by a human, with all state transitions and executions logged in `github_action_logs`.

---

## Benchmark Results

Measured directly against **live PostgreSQL 16 + `pgvector`** on **`spring-projects/spring-petclinic`** (`119` files, `531` chunks, `531` `gemini-embedding-001` `1536`-d vectors; saved in [`benchmark/results/live-gemini-3modes.json`](benchmark/results/live-gemini-3modes.json) and [`benchmark/results/phase8-evaluation.json`](benchmark/results/phase8-evaluation.json)):

| Retrieval Mode | Scope | Recall@5 | Recall@10 | MRR | Average Latency | Notes |
|---|---|---:|---:|---:|---:|---|
| **BM25** (`rank-bm25`) | Live `spring-petclinic` (`22` questions) | **86.36%** (`0.8636`) | 90.91% (`0.9091`) | **0.7254** | `11.23 ms` (`live-gemini-3modes`) / `2.97 ms` warm (`phase8-evaluation`) | Measured (Live) |
| **Vector** (`pgvector` + `gemini-embedding-001`) | Live `spring-petclinic` (`22` questions) | **97.73%** (`0.9773`) | 97.73% (`0.9773`) | **0.9659** | `1262.01 ms` (`live-gemini-3modes`) / `1245.48 ms` (`phase8-evaluation`) | Measured (Live) |
| **Hybrid RRF** (`rrf_k=60`) | Live `spring-petclinic` (`22` questions) | 95.45% (`0.9545`) | **100.00%** (`1.0000`) | **0.9255** | `1221.65 ms` (`live-gemini-3modes`) / `1291.90 ms` (`phase8-evaluation`) | Measured (Live) |

Additional Phase 8 verification metrics ([`benchmark/results/phase8-evaluation.json`](benchmark/results/phase8-evaluation.json)):
- **Citation Verification & Abstention:** `4/4` deterministic adversarial verifier checks (`100%` invalid citation rejection); `4/4` live `gemini-2.5-flash` RAG probes matched expected verification/abstention behavior (`7/7` valid citations on answerable probes; `INSUFFICIENT_EVIDENCE` on out-of-scope probes).
- **Architecture & Impact Accuracy:** `100%` role accuracy (`8/8` checked components) and `100%` expected Spring dependency edge recall (`7/7`) on `spring-petclinic` (`51` nodes, `121` edges); `Owner.java` reverse-BFS completed in `47.12 ms` (`4` direct dependents, `6` related tests, `17` cycles handled safely).
- **Incremental Sync Reuse:** On a controlled 48-file local Git update (`+1` added, `1` modified, `1` deleted, `46` unchanged), incremental sync skipped AST re-parsing on `46/48` files (**`95.8%`** avoided).

---

## Benchmark Dataset & Quota Behavior

- **22 Manually Verified Questions:** Retrieval evaluations above were run against [`benchmark/questions.json`](benchmark/questions.json), containing **22 manually verified questions** paired with ground-truth target files in `spring-projects/spring-petclinic`.
- **Impact of Gemini API Quotas on Live Runs:** Live `Vector` and `Hybrid RRF` benchmarks require calling Gemini to embed evaluation queries at runtime. When Gemini Free Tier quotas (`100` items/min, `30,000` tokens/min, and daily request limits) are exhausted, fresh live semantic evaluations cannot embed queries until quota resets.
- **Transparent Status Reporting:** During quota exhaustion, [`backend/app/evaluation/runner.py`](backend/app/evaluation/runner.py) persists only `BM25` (`COMPLETED`), labels `VECTOR` as `SKIPPED_QUOTA` and `HYBRID_RRF` as `DEGRADED` with reset hints, skips duplicate Gemini requests within the run, and never stores BM25 fallback output as `VECTOR` or `HYBRID_RRF` scores.

---

## Security Measures & Known Limitations

### Security Controls
- **GitHub URL / SSRF Guard:** Restricts clones to HTTPS URLs on `ALLOWED_GITHUB_HOSTS` and rejects private/loopback/link-local IPs and embedded URL credentials.
- **Path Traversal & SQL Safety:** Rejects `..`, `\`, null bytes, drive prefixes, and external symlinks (`400`); escapes SQL `ILIKE` wildcards and uses bound SQLAlchemy queries.
- **Secret Scanning & Redaction:** Skips sensitive files (`.env*`, `.pem`, keystores) and common key patterns (Google `AIza*`, GitHub `ghp_`/`github_pat_*`, OpenAI `sk-*`, AWS `AKIA*`) during ingestion, and redacts credentials in persisted error logs.
- **Prompt Injection Isolation:** Wraps repository snippets inside `<repository_evidence>` delimiters labeled as untrusted data.
- **Security Headers & CORS:** Sets `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, and `Permissions-Policy`, and disables `allow_credentials` if wildcard CORS (`*`) is set in production.
- **Webhook & Execution Boundaries:** Verifies `X-Hub-Signature-256` with constant-time HMAC, deduplicates `X-GitHub-Delivery`, runs tests in disposable clones with scrubbed environment variables and allowlisted profiles, and gates remote GitHub writes behind `APPROVED` proposals.

### Known Limitations
- **No Built-In API Authentication or RBAC:** REST endpoints under `/api/v1/*` have no built-in user login, JWT verification, or multi-tenant RBAC. CogniCode is intended for local development or deployment behind an authenticating reverse proxy / private network boundary; no public production deployment is claimed.
- **Gemini Embedding Quotas:** Free-tier RPM/TPM/daily limits can slow initial repository embedding or defer live `Vector`/`Hybrid RRF` benchmark runs until quota resets.
- **Static Analysis Scope:** AST dependency and impact graphs do not capture runtime reflection, dynamic dependency wiring, or external message/HTTP contracts.
- **Nested Docker Test Suites:** Integration tests that start Docker Compose or Testcontainers fail inside isolated sandboxes without Docker daemon access unless an external database host is supplied.
- **GitHub Write Token Requirement:** Executing approved remote GitHub write proposals via MCP requires configuring a valid `GITHUB_TOKEN`.

---

## Screenshots

Captured directly from the live CogniCode UI running against indexed `spring-projects/spring-petclinic` (`119` files, `243` AST symbols, `531` chunks) in PostgreSQL 16 + `pgvector`:

### Dashboard Overview
![CogniCode Dashboard](docs/screenshots/01-dashboard.png)

### Repository Explorer & AST Inspector
![Repository Explorer](docs/screenshots/02-repository-explorer.png)

### AI Code Chat with Verified Citations
![AI Code Chat with Verified Citations](docs/screenshots/03-ai-chat-verified-citations.png)

### Architecture Explorer
![Architecture Explorer](docs/screenshots/04-architecture-explorer.png)

### Reverse-Dependency Impact Analysis
![Impact Analysis](docs/screenshots/05-impact-analysis.png)

### Repository Activity & Incremental Sync History
![Repository Activity & Sync History](docs/screenshots/06-activity-sync-history.png)

### GitHub Contribution Assistant (MCP)
![GitHub Contribution Assistant](docs/screenshots/07-contribution-assistant.png)

### Benchmark & Evaluation
![Benchmark & Evaluation](docs/screenshots/08-benchmark-evaluation.png)

### Settings & Provider Readiness
![Settings & Provider Readiness](docs/screenshots/09-settings.png)

---

## Local Installation & Setup

### Prerequisites
- **Python** `3.12+` (tested on `3.13.5`)
- **Node.js** `20+` / `22+` and `npm`
- **Docker Desktop** (for PostgreSQL 16 + `pgvector`)
- **Git**

### 1. Start PostgreSQL 16 + `pgvector`
From the repository root:
```bash
docker compose up -d
```
Starts container `cognicode-postgres` (`pgvector/pgvector:pg16`), runs [`backend/app/database/init_pgvector.sql`](backend/app/database/init_pgvector.sql), and exposes PostgreSQL on **`localhost:5433`**.

### 2. Configure & Run the Backend (`FastAPI`)
From `backend/`:

Windows PowerShell:
```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
# Edit .env: match local PostgreSQL credentials from docker-compose.yml and add your AI / optional GitHub keys
python -m alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

macOS / Linux:
```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Edit .env: match local PostgreSQL credentials from docker-compose.yml and add your AI / optional GitHub keys
python -m alembic upgrade head
uvicorn app.main:app --reload --port 8000
```
- Backend API: `http://127.0.0.1:8000` (Swagger UI at `/docs`, health check at `/api/v1/health`).

### 3. Start the Frontend (`React + Vite`)
From a second terminal at `frontend/`:
```bash
cd frontend
npm install
npm run dev
```
- Frontend UI: `http://localhost:5173` (proxies `/api` requests to `http://127.0.0.1:8000` per [`frontend/vite.config.ts`](frontend/vite.config.ts)).

### Optional: Containerized Stack Configuration
For local or self-hosted container builds using Nginx, multi-worker Uvicorn (`--workers ${UVICORN_WORKERS:-2}`), and startup Alembic migrations, see [`docker-compose.prod.yml`](docker-compose.prod.yml) and [`docs/deployment.md`](docs/deployment.md).

---

## Environment Variables

All runtime settings below match [`backend/.env.example`](backend/.env.example) (plus container overrides in [`docker-compose.prod.yml`](docker-compose.prod.yml)). **Use placeholders only—never commit secrets or passwords.**

| Variable | Purpose | Example Placeholder |
|---|---|---|
| `APP_NAME` | Application display name | `CogniCode` |
| `APP_ENV` | Runtime environment (`development` / `production`) | `development` |
| `LOG_LEVEL` | Python logging level | `INFO` |
| `CORS_ORIGINS` | JSON array of allowed frontend origins (avoid `["*"]` outside local dev) | `["http://localhost:5173","http://127.0.0.1:5173"]` |
| `DATABASE_URL` | Async SQLAlchemy URL (`asyncpg`) | `postgresql+asyncpg://cognicode:<db_password>@localhost:5433/cognicode` |
| `DATABASE_SYNC_URL` | Sync SQLAlchemy/Alembic URL (`psycopg`) | `postgresql+psycopg://cognicode:<db_password>@localhost:5433/cognicode` |
| `REPO_STORAGE_DIR` | Local checkout storage directory | `./data/repos` |
| `MAX_FILE_SIZE_BYTES` | Maximum indexed source file size in bytes | `524288` |
| `MAX_REPO_SIZE_MB` | Maximum cloned repository size in MB | `100` |
| `CLONE_TIMEOUT_SECONDS` | Git clone timeout in seconds | `120` |
| `GITHUB_API_TIMEOUT_SECONDS` | GitHub HTTP client timeout in seconds | `15` |
| `ALLOWED_GITHUB_HOSTS` | JSON allowlist of Git hosts | `["github.com"]` |
| `LLM_PROVIDER` | Chat provider (`openai` / OpenAI-compatible) | `openai` |
| `EMBEDDING_PROVIDER` | Embedding backend (`auto`, `openai`, or `gemini`) | `auto` |
| `OPENAI_API_KEY` | Key for OpenAI or OpenAI-compatible endpoint | `your_openai_api_key_here` |
| `OPENAI_BASE_URL` | Optional custom OpenAI-compatible base URL | `` |
| `OPENAI_EMBEDDING_MODEL` | OpenAI embedding model | `text-embedding-3-small` |
| `OPENAI_CHAT_MODEL` | Chat model identifier | `gpt-4o-mini` |
| `GEMINI_API_KEY` | Google Gemini REST API key (`gemini-embedding-001`) | `your_gemini_api_key_here` |
| `GEMINI_EMBEDDING_MODEL` | Gemini embedding model | `gemini-embedding-001` |
| `EMBEDDING_DIMENSIONS` | Vector dimension matching `vector(1536)` | `1536` |
| `ENABLE_RERANKER` | Feature flag for optional reranker (`false` default) | `false` |
| `GITHUB_TOKEN` | Fine-grained PAT for authenticated GitHub API / MCP actions | `your_github_fine_grained_pat_here` |
| `GITHUB_WEBHOOK_SECRET` | Shared HMAC-SHA256 secret for push webhooks | `your_webhook_hmac_secret_here` |
| `GITHUB_MCP_MODE` | MCP transport mode (`builtin`, `stdio`, `remote_http`) | `builtin` |
| `GITHUB_MCP_URL` | External Streamable HTTP MCP URL (when `remote_http`) | `` |
| `GITHUB_MCP_COMMAND` | External stdio MCP command (when `stdio`) | `` |
| `GITHUB_MCP_ARGS` | JSON array of CLI args for stdio MCP server | `[]` |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | Container DB credentials in `docker-compose.prod.yml` | `cognicode` / `replace-with-strong-password` / `cognicode` |

---

## Testing Results

Executed after the final code commit against live project configuration:

- **Backend Test Suite (`pytest`):**
  ```powershell
  backend\.venv\Scripts\pytest.exe backend\tests -v
  ```
  - **Result:** **`77 passed in 38.20s`** (`0` failed, `0` skipped) across unit and PostgreSQL integration tests (URL/SSRF validation, AST parsing, chunking, BM25/`pgvector`/Hybrid RRF, Gemini embedding batching/retries, citation verification & abstention, architecture & impact BFS, incremental sync & webhooks, MCP PR validation & sandbox test runner, security headers/CORS, Settings flags, and benchmark quota classification).
- **Frontend TypeScript & Build Verification:**
  ```bash
  cd frontend
  npx tsc --noEmit
  npm run build
  ```
  - **Result:** Both `npx tsc --noEmit` and `npm run build` (`tsc -b && vite build`) exited cleanly with code `0`, building the production `dist/` bundle without errors.

---

## Future Improvements

- **Authentication & RBAC:** Add JWT/OAuth login, repository-level permissions, and user identity binding for contribution approvals.
- **Durable Background Workers:** Move repository cloning, batch embedding generation, and sandbox test runs to a persistent job queue with streaming progress updates.
- **Cross-Encoder Reranking & Query Embedding Cache:** Activate neural reranking (`ENABLE_RERANKER`) and cache query embeddings in PostgreSQL/Redis to reduce repeat semantic search latency.
- **Containerized Ephemeral Test Sandboxes:** Run repository test suites inside rootless disposable containers with opt-in DB sidecars for Docker-dependent integration tests.
- **Additional AST Grammars:** Extend Tree-sitter symbol and dependency extraction to Go, Rust, C#, and multi-repository dependency graphs.

---

## Conclusion

CogniCode brings together Tree-sitter static analysis, versioned PostgreSQL + `pgvector` indexing, hybrid BM25/semantic retrieval, deterministic citation verification, and approval-gated MCP workflows into one coherent developer onboarding platform. Rather than trusting ungrounded AI output or running untrusted repository scripts directly, every workflow is snapshot-scoped, verifiable, and auditable.
