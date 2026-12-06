"""Phase 4 integration tests: LLM provider config, missing key handling, BM25 fallback, and Chat APIs."""

import hashlib
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import select

from app.config import Settings
from app.database.session import AsyncSessionLocal, check_database_health
from app.embeddings.openai_embedder import compute_chunk_content_hash
from app.main import app
from app.models.chat import Conversation
from app.models.enums import EvidenceStatus, VersionStatus
from app.models.repository import (
    CodeChunk,
    IndexedFile,
    Repository,
    RepositoryVersion,
)
from app.rag.llm_provider import LLMConfigError, get_llm_provider
from app.rag.prompt_builder import ProposedCitation, ProposedClaim, StructuredRAGResponse
from app.rag.service import answer_repository_question
from app.retrieval.bm25_retriever import invalidate_bm25_cache


def test_llm_provider_factory_rejects_unconfigured_or_unknown() -> None:
    provider = get_llm_provider(Settings(openai_api_key="your_openai_api_key_here"))
    assert provider.is_configured is False

    with pytest.raises(LLMConfigError):
        get_llm_provider(Settings(llm_provider="unknown-provider"))


@pytest.mark.asyncio
async def test_chat_api_missing_key_bm25_fallback_isolation_and_fixture_rag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.api.chat.get_settings", lambda: Settings(openai_api_key=""))
    health = await check_database_health()
    if not health.connected:
        pytest.skip("PostgreSQL not connected.")

    suffix = uuid.uuid4().hex[:8]
    created_repos: list[uuid.UUID] = []

    payment_code = (
        "class PaymentProcessor:\n"
        "    def charge_order(self, order_id: str, total_cents: int) -> str:\n"
        "        return f'charged:{order_id}:{total_cents}'\n"
    )

    try:
        async with AsyncSessionLocal() as db:
            repo_a = Repository(
                url=f"https://github.com/cognicode-verify/phase4-a-{suffix}",
                owner="cognicode-verify",
                name=f"phase4-a-{suffix}",
                default_branch="main",
            )
            repo_b = Repository(
                url=f"https://github.com/cognicode-verify/phase4-b-{suffix}",
                owner="cognicode-verify",
                name=f"phase4-b-{suffix}",
                default_branch="main",
            )
            db.add_all([repo_a, repo_b])
            await db.flush()
            created_repos.extend([repo_a.id, repo_b.id])

            ver_a = RepositoryVersion(
                repository_id=repo_a.id,
                commit_sha=f"a-{suffix}",
                status=VersionStatus.COMPLETED,
                progress_pct=100,
            )
            ver_b = RepositoryVersion(
                repository_id=repo_b.id,
                commit_sha=f"b-{suffix}",
                status=VersionStatus.COMPLETED,
                progress_pct=100,
            )
            db.add_all([ver_a, ver_b])
            await db.flush()
            repo_a.active_version_id = ver_a.id
            repo_b.active_version_id = ver_b.id

            f_a = IndexedFile(
                version_id=ver_a.id,
                file_path="app/services/payment_processor.py",
                language="python",
                sha256=hashlib.sha256(payment_code.encode()).hexdigest(),
                size_bytes=len(payment_code),
                line_count=3,
                content=payment_code,
                is_important=True,
            )
            db.add(f_a)
            await db.flush()
            db.add(
                CodeChunk(
                    version_id=ver_a.id,
                    file_id=f_a.id,
                    chunk_index=0,
                    language="python",
                    file_path="app/services/payment_processor.py",
                    symbol_name="PaymentProcessor.charge_order",
                    chunk_type="method",
                    start_line=1,
                    end_line=3,
                    content=payment_code,
                    content_hash=compute_chunk_content_hash(
                        "app/services/payment_processor.py",
                        "PaymentProcessor.charge_order",
                        payment_code,
                    ),
                    token_count=12,
                )
            )
            await db.commit()
            invalidate_bm25_cache()

            # 1. Test Chat API endpoints with NO OpenAI key configured
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                conv_resp = await client.post(
                    f"/api/v1/repositories/{repo_a.id}/conversations",
                    json={"title": "Payment flow check"},
                )
                assert conv_resp.status_code == 201
                conv_id = conv_resp.json()["id"]

                # Repository isolation: Repo B cannot read Repo A's conversation
                iso_resp = await client.get(
                    f"/api/v1/repositories/{repo_b.id}/conversations/{conv_id}/messages"
                )
                assert iso_resp.status_code == 404

                # Validation: 1-char question rejected with 422
                bad_q = await client.post(
                    f"/api/v1/repositories/{repo_a.id}/conversations/{conv_id}/ask",
                    json={"question": "?"},
                )
                assert bad_q.status_code == 422

                # Missing API key returns 503 with real BM25 retrieved snippets & saves NO fake answer
                no_key_resp = await client.post(
                    f"/api/v1/repositories/{repo_a.id}/conversations/{conv_id}/ask",
                    json={"question": "How does PaymentProcessor charge_order work?"},
                )
                assert no_key_resp.status_code == 503
                detail = no_key_resp.json()["detail"]
                assert detail["code"] == "llm_not_configured"
                assert detail["retrieval_mode"] == "bm25_fallback"
                assert len(detail["retrieved_chunks"]) == 1
                assert detail["retrieved_chunks"][0]["file_path"] == "app/services/payment_processor.py"

                msgs_after_503 = await client.get(
                    f"/api/v1/repositories/{repo_a.id}/conversations/{conv_id}/messages"
                )
                assert msgs_after_503.status_code == 200
                assert msgs_after_503.json() == []

            # 2. Test full RAG + CitationVerifier using an explicitly marked test fixture LLM
            class FixtureMockLLMProvider:
                provider_name = "test-fixture-mock"
                model_name = "mock-fixture"
                is_configured = True

                async def generate_json(self, messages, schema_cls, temperature=0.1):  # noqa: ANN001, ARG002
                    return StructuredRAGResponse(
                        answer_markdown="`PaymentProcessor.charge_order` charges the order and returns a status string.",
                        abstained=False,
                        claims=[
                            ProposedClaim(
                                statement="PaymentProcessor.charge_order formats charged order status.",
                                claim_type="VERIFIED_FACT",
                                citations=[
                                    ProposedCitation(
                                        file_path="app/services/payment_processor.py",
                                        start_line=1,
                                        end_line=3,
                                        quoted_snippet="def charge_order(self, order_id: str, total_cents: int) -> str:",
                                        explanation="Defines charge_order on PaymentProcessor.",
                                    )
                                ],
                            )
                        ],
                    )

            conv_row = await db.scalar(
                select(Conversation).where(Conversation.id == uuid.UUID(conv_id))
            )
            assert conv_row is not None
            outcome = await answer_repository_question(
                repository=repo_a,
                conversation=conv_row,
                question="How does PaymentProcessor charge_order work?",
                db=db,
                llm_provider=FixtureMockLLMProvider(),  # type: ignore[arg-type]
            )
            assert outcome.retrieval_mode == "bm25_fallback"
            assert outcome.verification.evidence_status == EvidenceStatus.VERIFIED
            assert len(outcome.verification.verified_citations) == 1

            # 3. Verify messages persisted & conversation deletion works
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                hist = await client.get(
                    f"/api/v1/repositories/{repo_a.id}/conversations/{conv_id}/messages"
                )
                assert hist.status_code == 200
                assert len(hist.json()) == 2
                assert hist.json()[1]["evidence_status"] == "VERIFIED"

                del_resp = await client.delete(
                    f"/api/v1/repositories/{repo_a.id}/conversations/{conv_id}"
                )
                assert del_resp.status_code == 204
    finally:
        invalidate_bm25_cache()
        async with AsyncSessionLocal() as db:
            for rid in created_repos:
                row = await db.scalar(select(Repository).where(Repository.id == rid))
                if row is not None:
                    await db.delete(row)
            await db.commit()
