"""Phase 8 security hardening, cross-repo isolation, and evaluation regression tests."""

import hashlib
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import select

from app.database.session import AsyncSessionLocal, check_database_health
from app.evaluation.metrics import compute_recall_at_k
from app.evaluation.runner import run_retrieval_benchmark
from app.ingestion.secret_scanner import contains_inline_secret, is_sensitive_filename
from app.main import app, has_wildcard_origin
from app.models.benchmark import BenchmarkQuestion
from app.models.enums import EvidenceStatus, RetrievalMode, VersionStatus
from app.models.repository import CodeChunk, IndexedFile, Repository, RepositoryVersion
from app.embeddings.openai_embedder import compute_chunk_content_hash
from app.rag.prompt_builder import ProposedCitation, ProposedClaim, StructuredRAGResponse
from app.retrieval.types import RetrievedChunk
from app.verification.citation_verifier import verify_rag_response


def test_secret_scanner_detects_google_aiza_and_sensitive_files() -> None:
    fake_gemini = "AIza" + "AbCdEfGhIjKlMnOpQrStUvWxYz123456789"
    assert contains_inline_secret(f'API_KEY = "{fake_gemini}"') is True
    assert contains_inline_secret("def safe(): return 42") is False
    assert is_sensitive_filename(".env") is True
    assert is_sensitive_filename(".env.production") is True
    assert is_sensitive_filename(".env.example") is False
    assert is_sensitive_filename("config/service-account-prod.json") is True


def test_cors_wildcard_guard_and_recall_at_10_metric() -> None:
    assert has_wildcard_origin is False
    ranked = [f"f{i}.py" for i in range(1, 11)]
    assert compute_recall_at_k(ranked, ["f8.py"], k=5) == 0.0
    assert compute_recall_at_k(ranked, ["f8.py"], k=10) == 1.0


@pytest.mark.asyncio
async def test_security_headers_path_traversal_wildcard_escape_and_repo_isolation() -> None:
    health = await check_database_health()
    if not health.connected:
        pytest.skip("PostgreSQL not connected.")

    suffix = uuid.uuid4().hex[:8]
    created_repo_ids: list[uuid.UUID] = []

    try:
        async with AsyncSessionLocal() as db:
            repo_a = Repository(
                url=f"https://github.com/cognicode-sec/iso-a-{suffix}",
                owner="cognicode-sec",
                name=f"iso-a-{suffix}",
                default_branch="main",
            )
            repo_b = Repository(
                url=f"https://github.com/cognicode-sec/iso-b-{suffix}",
                owner="cognicode-sec",
                name=f"iso-b-{suffix}",
                default_branch="main",
            )
            db.add_all([repo_a, repo_b])
            await db.flush()
            created_repo_ids.extend([repo_a.id, repo_b.id])

            va = RepositoryVersion(
                repository_id=repo_a.id,
                commit_sha=f"va-{suffix}",
                status=VersionStatus.COMPLETED,
                progress_pct=100,
            )
            vb = RepositoryVersion(
                repository_id=repo_b.id,
                commit_sha=f"vb-{suffix}",
                status=VersionStatus.COMPLETED,
                progress_pct=100,
            )
            db.add_all([va, vb])
            await db.flush()
            repo_a.active_version_id = va.id
            repo_b.active_version_id = vb.id

            code_a = "def secret_alpha_only():\n    return 'alpha'\n"
            code_b = "def isolated_beta_secret():\n    return 'beta'\n"

            file_a = IndexedFile(
                version_id=va.id,
                file_path="src/alpha.py",
                language="python",
                sha256=hashlib.sha256(code_a.encode()).hexdigest(),
                size_bytes=len(code_a),
                line_count=2,
                content=code_a,
                is_important=True,
            )
            file_b = IndexedFile(
                version_id=vb.id,
                file_path="src/beta_secret.py",
                language="python",
                sha256=hashlib.sha256(code_b.encode()).hexdigest(),
                size_bytes=len(code_b),
                line_count=2,
                content=code_b,
                is_important=True,
            )
            db.add_all([file_a, file_b])
            await db.flush()

            chunk_a = CodeChunk(
                version_id=va.id,
                file_id=file_a.id,
                chunk_index=0,
                language="python",
                file_path="src/alpha.py",
                symbol_name="secret_alpha_only",
                chunk_type="function",
                start_line=1,
                end_line=2,
                content=code_a,
                content_hash=compute_chunk_content_hash("src/alpha.py", "secret_alpha_only", code_a),
                token_count=4,
            )
            db.add(chunk_a)
            await db.commit()

            repo_a_id = repo_a.id
            repo_b_id = repo_b.id
            va_id = va.id
            vb_id = vb.id

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Security headers verified on API responses
            resp_health = await client.get("/api/v1/health")
            assert resp_health.status_code == 200
            assert resp_health.headers.get("x-content-type-options") == "nosniff"
            assert resp_health.headers.get("x-frame-options") == "DENY"
            assert resp_health.headers.get("referrer-policy") == "strict-origin-when-cross-origin"

            # 2. Explorer file traversal payloads blocked with 400
            for bad_path in (
                "../secret.txt",
                "src\\..\\secret.txt",
                "/etc/passwd",
                "C:/Windows/win.ini",
            ):
                bad_resp = await client.get(
                    f"/api/v1/repositories/{repo_a_id}/files",
                    params={"path": bad_path},
                )
                assert bad_resp.status_code == 400, f"Expected 400 for {bad_path!r}"

            # 3. Valid file path works & respects repo isolation
            ok_resp = await client.get(
                f"/api/v1/repositories/{repo_a_id}/files",
                params={"path": "src/alpha.py"},
            )
            assert ok_resp.status_code == 200
            iso_resp = await client.get(
                f"/api/v1/repositories/{repo_a_id}/files",
                params={"path": "src/beta_secret.py"},
            )
            assert iso_resp.status_code == 404

            # 4. ILIKE wildcard % must NOT match everything
            wild_resp = await client.get(
                f"/api/v1/repositories/{repo_a_id}/search",
                params={"q": "%"},
            )
            assert wild_resp.status_code == 200
            assert wild_resp.json()["hits"] == []

            # 5. Explorer search isolation (repo B files never leak into repo A)
            cross_search = await client.get(
                f"/api/v1/repositories/{repo_a_id}/search",
                params={"q": "beta_secret"},
            )
            assert cross_search.status_code == 200
            assert cross_search.json()["hits"] == []

            # 6. Cross-repo citation verifier blocks citing another repo's unindexed path
            async with AsyncSessionLocal() as db:
                forged = StructuredRAGResponse(
                    answer_markdown="Beta handles it.",
                    abstained=False,
                    claims=[
                        ProposedClaim(
                            statement="isolated_beta_secret returns beta.",
                            claim_type="VERIFIED_FACT",
                            citations=[
                                ProposedCitation(
                                    file_path="src/beta_secret.py",
                                    start_line=1,
                                    end_line=2,
                                    quoted_snippet="return 'beta'",
                                    explanation="Cross-repo citation probe",
                                )
                            ],
                        )
                    ],
                )
                retrieved_a = [
                    RetrievedChunk(
                        chunk_id=chunk_a.id,
                        repository_id=repo_a_id,
                        version_id=va_id,
                        file_path="src/alpha.py",
                        language="python",
                        symbol_name="secret_alpha_only",
                        chunk_type="function",
                        start_line=1,
                        end_line=2,
                        content=code_a,
                        score=1.0,
                        retrieval_method="bm25",
                    )
                ]
                ver_res = await verify_rag_response(va_id, forged, retrieved_a, db)
                assert ver_res.evidence_status == EvidenceStatus.INSUFFICIENT_EVIDENCE
                assert len(ver_res.rejected_citations) == 1

            # 7. Retrieval benchmark records recall_at_10 cleanly
            async with AsyncSessionLocal() as db:
                repo_a_row = await db.scalar(select(Repository).where(Repository.id == repo_a_id))
                va_row = await db.scalar(select(RepositoryVersion).where(RepositoryVersion.id == va_id))
                q_row = BenchmarkQuestion(
                    repository_id=repo_a_id,
                    repo_slug=f"cognicode-sec/iso-a-{suffix}",
                    question="Where is secret_alpha_only implemented?",
                    expected_answer="In src/alpha.py",
                    ground_truth_files=["src/alpha.py"],
                    ground_truth_ranges=[],
                    ground_truth_symbols=["secret_alpha_only"],
                    expected_evidence_state=EvidenceStatus.VERIFIED,
                    category="security-test",
                )
                db.add(q_row)
                await db.commit()
                await db.refresh(q_row)

                outcome = await run_retrieval_benchmark(
                    repository=repo_a_row,
                    version=va_row,
                    questions=[q_row],
                    modes=[RetrievalMode.BM25],
                    run_name=f"phase8-sec-{suffix}",
                    db=db,
                )
                assert len(outcome.results) == 1
                res_row = outcome.results[0]
                assert res_row.recall_at_5 == 1.0
                assert res_row.config_json["recall_at_10"] == 1.0
                assert res_row.per_question_results[0]["recall_at_10"] == 1.0

                await db.delete(res_row)
                await db.delete(q_row)
                await db.commit()
    finally:
        async with AsyncSessionLocal() as db:
            for rid in created_repo_ids:
                row = await db.scalar(select(Repository).where(Repository.id == rid))
                if row is not None:
                    await db.delete(row)
            await db.commit()
