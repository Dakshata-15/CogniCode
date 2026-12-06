"""Tests for QA polish improvements: Gemini Settings, PR vs Issue MCP error, and Benchmark quota/fallback handling."""

import hashlib
from unittest.mock import patch
import uuid

import httpx
from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import select

from app.config import Settings
from app.database.session import AsyncSessionLocal, check_database_health
from app.embeddings.base import EmbeddingGenerationError
from app.embeddings.openai_embedder import compute_chunk_content_hash
from app.evaluation.runner import run_retrieval_benchmark
from app.main import app
from app.mcp.client import GitHubMCPClient, MCPExecutionError
from app.models.benchmark import BenchmarkQuestion, BenchmarkResult
from app.models.enums import EvidenceStatus, RetrievalMode, VersionStatus
from app.models.repository import CodeChunk, Embedding, IndexedFile, Repository, RepositoryVersion
from app.retrieval.types import RetrievedChunk


@pytest.mark.asyncio
async def test_settings_endpoint_reports_gemini_embedding_provider_without_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_key = "AIzaSyFakeSecretMustNeverBeExposedInSettings123"
    monkeypatch.setattr(
        "app.api.settings.get_settings",
        lambda: Settings(
            embedding_provider="gemini",
            openai_api_key=fake_key,
            openai_base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
            openai_chat_model="gemini-2.5-flash",
            gemini_embedding_model="gemini-embedding-001",
            github_token="ghp_FakeGitHubPatMustNotLeak01234567890123",
            github_webhook_secret="whsec_must_not_leak",
        ),
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        resp = await client.get("/api/v1/settings")
    assert resp.status_code == 200
    body = resp.json()
    raw = resp.text
    assert fake_key not in raw
    assert "ghp_FakeGitHubPatMustNotLeak" not in raw
    assert "whsec_must_not_leak" not in raw
    assert body["embedding_provider"] == "gemini"
    assert body["embedding_model"] == "gemini-embedding-001"
    assert body["embedding_configured"] is True
    assert body["llm_configured"] is True
    assert body["openai_chat_model"] == "gemini-2.5-flash"


@pytest.mark.asyncio
async def test_mcp_get_issue_returns_clear_tool_error_for_pull_requests_and_preserves_valid_issues(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/issues/1"):
            return httpx.Response(
                200,
                json={
                    "number": 1,
                    "title": "PR Title",
                    "body": "PR body",
                    "pull_request": {"url": "https://api.github.com/repos/org/repo/pulls/1"},
                },
            )
        if path.endswith("/issues/42/comments"):
            return httpx.Response(200, json=[])
        if path.endswith("/issues/42"):
            return httpx.Response(
                200,
                json={
                    "number": 42,
                    "title": "Real bug issue",
                    "body": "Bug details",
                    "state": "open",
                    "user": {"login": "alice"},
                    "labels": [{"name": "bug"}],
                    "comments": 0,
                    "html_url": "https://github.com/org/repo/issues/42",
                },
            )
        return httpx.Response(404, json={"message": "Not Found"})

    cfg = Settings(github_mcp_mode="builtin", openai_api_key="")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = GitHubMCPClient(settings=cfg, http_client=http_client)

        with pytest.raises(MCPExecutionError, match="is a Pull Request, not an Issue"):
            await client.get_issue_with_comments("org", "repo", 1)

        valid = await client.get_issue_with_comments("org", "repo", 42)
        assert valid["number"] == 42
        assert valid["title"] == "Real bug issue"

        with pytest.raises(MCPExecutionError, match="not found"):
            await client.get_issue_with_comments("org", "repo", 999)

    # Also verify HTTP /analyze-issue maps PR reference to 422 cleanly without 502 masking
    health = await check_database_health()
    if not health.connected:
        return

    suffix = uuid.uuid4().hex[:8]
    repo_id: uuid.UUID | None = None
    try:
        async with AsyncSessionLocal() as db:
            repo = Repository(
                url=f"https://github.com/org/pr-check-{suffix}",
                owner="org",
                name=f"pr-check-{suffix}",
                default_branch="main",
            )
            db.add(repo)
            await db.flush()
            repo_id = repo.id
            ver = RepositoryVersion(
                repository_id=repo.id,
                commit_sha=f"v-{suffix}",
                status=VersionStatus.COMPLETED,
                progress_pct=100,
            )
            db.add(ver)
            await db.flush()
            repo.active_version_id = ver.id
            await db.commit()

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as pr_http:
            monkeypatch.setattr(
                "app.api.contributions.GitHubMCPClient",
                lambda settings=None: GitHubMCPClient(settings=cfg, http_client=pr_http),
            )
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as api:
                resp = await api.post(
                    f"/api/v1/repositories/{repo_id}/contributions/analyze-issue",
                    json={"issue_ref": "1"},
                )
        assert resp.status_code == 422
        assert "Pull Request" in resp.json()["detail"]
    finally:
        if repo_id is not None:
            async with AsyncSessionLocal() as db:
                row = await db.scalar(select(Repository).where(Repository.id == repo_id))
                if row is not None:
                    await db.delete(row)
                    await db.commit()


@pytest.mark.asyncio
async def test_benchmark_runner_quota_exhaustion_degraded_short_circuit_and_success() -> None:
    health = await check_database_health()
    if not (health.connected and health.pgvector_enabled):
        pytest.skip("PostgreSQL with pgvector not connected.")

    suffix = uuid.uuid4().hex[:8]
    repo_id: uuid.UUID | None = None
    question_id: uuid.UUID | None = None
    created_result_ids: list[uuid.UUID] = []

    try:
        async with AsyncSessionLocal() as db:
            repo = Repository(
                url=f"https://github.com/cognicode-bench/qa-{suffix}",
                owner="cognicode-bench",
                name=f"qa-{suffix}",
                default_branch="main",
            )
            db.add(repo)
            await db.flush()
            repo_id = repo.id

            ver = RepositoryVersion(
                repository_id=repo.id,
                commit_sha=f"v-{suffix}",
                status=VersionStatus.COMPLETED,
                progress_pct=100,
            )
            db.add(ver)
            await db.flush()
            repo.active_version_id = ver.id

            code = "def findOwnerByLastName(name):\n    return owners.filter(lastName=name)\n"
            f = IndexedFile(
                version_id=ver.id,
                file_path="src/OwnerController.py",
                language="python",
                sha256=hashlib.sha256(code.encode()).hexdigest(),
                size_bytes=len(code),
                line_count=2,
                content=code,
                is_important=True,
            )
            db.add(f)
            await db.flush()
            ch = CodeChunk(
                version_id=ver.id,
                file_id=f.id,
                chunk_index=0,
                language="python",
                file_path="src/OwnerController.py",
                symbol_name="findOwnerByLastName",
                chunk_type="function",
                start_line=1,
                end_line=2,
                content=code,
                content_hash=compute_chunk_content_hash("src/OwnerController.py", "findOwnerByLastName", code),
                token_count=8,
            )
            db.add(ch)
            await db.flush()
            db.add(
                Embedding(
                    chunk_id=ch.id,
                    version_id=ver.id,
                    model_name="gemini-embedding-001",
                    embedding=[0.1] * 1536,
                )
            )
            q = BenchmarkQuestion(
                repository_id=repo.id,
                repo_slug=f"{repo.owner}/{repo.name}",
                question="How does OwnerController find owners by last name?",
                expected_answer="findOwnerByLastName filters owners.",
                ground_truth_files=["src/OwnerController.py"],
                ground_truth_ranges=[],
                ground_truth_symbols=["findOwnerByLastName"],
                expected_evidence_state=EvidenceStatus.VERIFIED,
                category="qa",
            )
            db.add(q)
            await db.commit()
            await db.refresh(q)
            question_id = q.id

            fake_key = "AIzaSyBenchKeyMustNeverLeakInErrors123456"
            cfg = Settings(
                embedding_provider="gemini",
                openai_api_key=fake_key,
                gemini_embedding_model="gemini-embedding-001",
                embedding_dimensions=1536,
            )

            # Case 1: Daily quota exhausted -> BM25 succeeds, Vector is SKIPPED_QUOTA, Hybrid short-circuits as DEGRADED without extra API call or fake DB row
            vec_calls = 0

            async def quota_search_vector(**kwargs):  # noqa: ANN003
                nonlocal vec_calls
                vec_calls += 1
                raise EmbeddingGenerationError(
                    f"Gemini embeddings daily quota exhausted (HTTP 429) key={fake_key}. Please retry in 16h40m."
                )

            with (
                patch("app.evaluation.runner.search_vector", side_effect=quota_search_vector),
                patch("app.retrieval.hybrid_rrf.search_vector", side_effect=quota_search_vector),
            ):
                quota_outcome = await run_retrieval_benchmark(
                    repository=repo,
                    version=ver,
                    questions=[q],
                    modes=[RetrievalMode.BM25, RetrievalMode.VECTOR, RetrievalMode.HYBRID_RRF],
                    run_name=f"qa-quota-{suffix}",
                    db=db,
                    settings=cfg,
                )

            assert vec_calls == 1, "Hybrid RRF must short-circuit after daily quota exhaustion is confirmed in the same run"
            assert quota_outcome.status == "DEGRADED"
            assert len(quota_outcome.results) == 1
            assert quota_outcome.results[0].retrieval_mode == RetrievalMode.BM25
            created_result_ids.extend(r.id for r in quota_outcome.results)

            reports_by_mode = {m.mode: m for m in quota_outcome.mode_reports}
            assert reports_by_mode[RetrievalMode.BM25].status == "COMPLETED"
            assert reports_by_mode[RetrievalMode.VECTOR].status == "SKIPPED_QUOTA"
            assert reports_by_mode[RetrievalMode.VECTOR].retry_hint is not None
            assert fake_key not in (reports_by_mode[RetrievalMode.VECTOR].reason or "")
            assert reports_by_mode[RetrievalMode.HYBRID_RRF].status == "DEGRADED"
            assert reports_by_mode[RetrievalMode.HYBRID_RRF].result_id is None

            # Confirm NO Vector or Hybrid result was persisted to DB
            stored_modes = list(
                (
                    await db.scalars(
                        select(BenchmarkResult.retrieval_mode).where(
                            BenchmarkResult.run_name == f"qa-quota-{suffix}"
                        )
                    )
                ).all()
            )
            assert stored_modes == [RetrievalMode.BM25]

            # Case 2: Genuine non-quota failure -> Vector is FAILED, nothing persisted
            async def boom_search_vector(**kwargs):  # noqa: ANN003
                raise EmbeddingGenerationError("Gemini embeddings API error (HTTP 500): upstream outage")

            with patch("app.evaluation.runner.search_vector", side_effect=boom_search_vector):
                fail_outcome = await run_retrieval_benchmark(
                    repository=repo,
                    version=ver,
                    questions=[q],
                    modes=[RetrievalMode.VECTOR],
                    run_name=f"qa-fail-{suffix}",
                    db=db,
                    settings=cfg,
                )
            assert fail_outcome.status == "FAILED"
            assert fail_outcome.results == []
            assert fail_outcome.mode_reports[0].status == "FAILED"

            # Case 3: Successful embeddings -> all 3 modes COMPLETED and saved
            hit = RetrievedChunk(
                chunk_id=ch.id,
                repository_id=repo.id,
                version_id=ver.id,
                file_path="src/OwnerController.py",
                language="python",
                symbol_name="findOwnerByLastName",
                chunk_type="function",
                start_line=1,
                end_line=2,
                content=code,
                score=0.95,
                retrieval_method="vector",
                vector_score=0.95,
                vector_rank=1,
            )

            async def ok_search_vector(**kwargs):  # noqa: ANN003
                return [hit]

            with (
                patch("app.evaluation.runner.search_vector", side_effect=ok_search_vector),
                patch("app.retrieval.hybrid_rrf.search_vector", side_effect=ok_search_vector),
            ):
                ok_outcome = await run_retrieval_benchmark(
                    repository=repo,
                    version=ver,
                    questions=[q],
                    modes=[RetrievalMode.BM25, RetrievalMode.VECTOR, RetrievalMode.HYBRID_RRF],
                    run_name=f"qa-ok-{suffix}",
                    db=db,
                    settings=cfg,
                )

            assert ok_outcome.status == "COMPLETED"
            assert len(ok_outcome.results) == 3
            assert ok_outcome.skipped_modes == []
            assert all(m.status == "COMPLETED" for m in ok_outcome.mode_reports)
            created_result_ids.extend(r.id for r in ok_outcome.results)
    finally:
        async with AsyncSessionLocal() as db:
            for rid_res in created_result_ids:
                row_res = await db.scalar(select(BenchmarkResult).where(BenchmarkResult.id == rid_res))
                if row_res is not None:
                    await db.delete(row_res)
            if question_id is not None:
                q_row = await db.scalar(select(BenchmarkQuestion).where(BenchmarkQuestion.id == question_id))
                if q_row is not None:
                    await db.delete(q_row)
            if repo_id is not None:
                repo_row = await db.scalar(select(Repository).where(Repository.id == repo_id))
                if repo_row is not None:
                    await db.delete(repo_row)
            await db.commit()
