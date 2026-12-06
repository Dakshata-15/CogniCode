"""Unit & PostgreSQL integration tests for the Google Gemini embedding provider and hybrid pipeline."""

import hashlib
import json
import math
import uuid

import httpx
import pytest
from sqlalchemy import func, select

from app.config import Settings
from app.database.session import AsyncSessionLocal, check_database_health
from app.embeddings import (
    EmbeddingConfigError,
    EmbeddingGenerationError,
    GeminiEmbeddingClient,
    OpenAIEmbeddingClient,
    compute_chunk_content_hash,
    generate_embeddings_for_version,
    get_embedding_client,
)
from app.models.enums import VersionStatus
from app.models.repository import CodeChunk, Embedding, IndexedFile, Repository, RepositoryVersion
from app.retrieval.hybrid_rrf import search_hybrid_rrf
from app.retrieval.vector_retriever import search_vector


def _semantic_vec(primary_idx: int, weight: float = 0.0) -> list[float]:
    vec = [0.0] * 1536
    vec[primary_idx] = 2.0  # Unnormalized on purpose to verify L2 normalization
    if weight:
        vec[(primary_idx + 1) % 1536] = weight
    return vec


def test_embedding_provider_selection_preserves_openai_and_chat_settings() -> None:
    openai_cfg = Settings(
        embedding_provider="openai",
        openai_api_key="sk-test-openai-key",
        openai_chat_model="gpt-4o-mini",
        embedding_dimensions=1536,
    )
    assert openai_cfg.resolved_embedding_provider == "openai"
    assert isinstance(get_embedding_client(openai_cfg), OpenAIEmbeddingClient)

    gemini_auto_cfg = Settings(
        embedding_provider="auto",
        openai_api_key="AIzaSyFakeKeyForUnitTestOnly1234567890123",
        openai_base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        openai_chat_model="gemini-2.5-flash",
        gemini_embedding_model="gemini-embedding-001",
        embedding_dimensions=1536,
    )
    assert gemini_auto_cfg.resolved_embedding_provider == "gemini"
    assert gemini_auto_cfg.resolved_embedding_model == "gemini-embedding-001"
    # Chat settings remain completely preserved
    assert gemini_auto_cfg.openai_chat_model == "gemini-2.5-flash"
    client = get_embedding_client(gemini_auto_cfg)
    assert isinstance(client, GeminiEmbeddingClient)
    assert client.model_name == "gemini-embedding-001"

    bad_provider_cfg = Settings(embedding_provider="unknown-backend", openai_api_key="sk-valid-key")
    with pytest.raises(EmbeddingConfigError, match="Unsupported EMBEDDING_PROVIDER"):
        get_embedding_client(bad_provider_cfg)


def test_gemini_missing_key_raises_config_error() -> None:
    cfg = Settings(
        embedding_provider="gemini",
        gemini_api_key="your_gemini_key",
        openai_api_key="",
    )
    with pytest.raises(EmbeddingConfigError, match="Gemini embeddings require"):
        GeminiEmbeddingClient(settings=cfg)


@pytest.mark.asyncio
async def test_gemini_retries_on_429_normalizes_1536_redacts_secrets_and_validates_dim() -> None:
    secret_key = "AIzaSySecretUnitKeyMustNeverLeakInErrors99"
    attempts = 0
    seen_task_types: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        assert request.headers.get("x-goog-api-key") == secret_key
        body = json.loads(request.content.decode("utf-8"))
        for req_item in body["requests"]:
            seen_task_types.append(req_item["taskType"])
            assert req_item["outputDimensionality"] == 1536

        if attempts == 1:
            return httpx.Response(
                429,
                headers={"Retry-After": "0.01"},
                json={"error": {"code": 429, "message": "Rate limit exceeded", "status": "RESOURCE_EXHAUSTED"}},
            )
        return httpx.Response(
            200,
            json={
                "embeddings": [
                    {"values": _semantic_vec(idx)} for idx in range(len(body["requests"]))
                ]
            },
        )

    transport = httpx.MockTransport(handler)
    cfg = Settings(
        embedding_provider="gemini",
        gemini_api_key=secret_key,
        gemini_embedding_model="gemini-embedding-001",
        embedding_dimensions=1536,
    )
    async with httpx.AsyncClient(transport=transport) as http_client:
        client = GeminiEmbeddingClient(settings=cfg, http_client=http_client)
        doc_vecs = await client.embed_texts(["class Owner {}", "class Pet {}"])
        assert attempts == 2
        assert len(doc_vecs) == 2
        assert all(len(v) == 1536 for v in doc_vecs)
        # Verify L2 unit normalization
        norm = math.sqrt(sum(x * x for x in doc_vecs[0]))
        assert norm == pytest.approx(1.0, abs=1e-6)

        q_vec = await client.embed_query("Where is Owner?")
        assert len(q_vec) == 1536
        assert "RETRIEVAL_DOCUMENT" in seen_task_types
        assert seen_task_types[-1] == "RETRIEVAL_QUERY"

    # Invalid API key must fail cleanly AND redact the raw key from any message
    def bad_key_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={
                "error": {
                    "code": 400,
                    "status": "INVALID_ARGUMENT",
                    "message": f"API key not valid: {secret_key}",
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(bad_key_handler)) as bad_http:
        bad_client = GeminiEmbeddingClient(settings=cfg, http_client=bad_http)
        with pytest.raises(EmbeddingConfigError) as exc_info:
            await bad_client.embed_texts(["test"], max_retries=0)
        msg = str(exc_info.value)
        assert secret_key not in msg
        assert "[REDACTED]" in msg

    # Wrong output dimension must raise EmbeddingGenerationError
    def wrong_dim_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"embeddings": [{"values": [0.1] * 768}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(wrong_dim_handler)) as dim_http:
        dim_client = GeminiEmbeddingClient(settings=cfg, http_client=dim_http)
        with pytest.raises(EmbeddingGenerationError, match="dimension mismatch"):
            await dim_client.embed_texts(["test"])

    # Daily quota exhaustion must fail fast without retrying or sleeping 65s
    daily_calls = 0

    def daily_quota_handler(request: httpx.Request) -> httpx.Response:
        nonlocal daily_calls
        daily_calls += 1
        return httpx.Response(
            429,
            json={
                "error": {
                    "code": 429,
                    "status": "RESOURCE_EXHAUSTED",
                    "message": "Embed content requests per day limit exceeded on Free Tier. Please retry in 18h.",
                    "details": [{"retryDelay": "68000s"}],
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(daily_quota_handler)) as daily_http:
        daily_client = GeminiEmbeddingClient(settings=cfg, http_client=daily_http)
        with pytest.raises(EmbeddingGenerationError, match="daily quota exhausted"):
            await daily_client.embed_texts(["test"], max_retries=5)
        assert daily_calls == 1


@pytest.mark.asyncio
async def test_gemini_pgvector_storage_cache_reuse_vector_hybrid_and_isolation() -> None:
    health = await check_database_health()
    if not (health.connected and health.pgvector_enabled):
        pytest.skip("PostgreSQL with pgvector not connected.")

    suffix = uuid.uuid4().hex[:8]
    created_repo_ids: list[uuid.UUID] = []

    embed_calls = 0

    def mock_gemini(request: httpx.Request) -> httpx.Response:
        nonlocal embed_calls
        embed_calls += 1
        body = json.loads(request.content.decode("utf-8"))
        out = []
        for item in body["requests"]:
            text = item["content"]["parts"][0]["text"]
            if "pet" in text.lower() or "validator" in text.lower():
                out.append({"values": _semantic_vec(0)})
            elif "visit" in text.lower():
                out.append({"values": _semantic_vec(1)})
            else:
                out.append({"values": _semantic_vec(2)})
        return httpx.Response(200, json={"embeddings": out})

    cfg = Settings(
        embedding_provider="gemini",
        gemini_api_key="AIzaSyMockDbIntegrationTestKey0123456789",
        gemini_embedding_model="gemini-embedding-001",
        embedding_dimensions=1536,
    )

    try:
        async with AsyncSessionLocal() as db:
            repo_a = Repository(
                url=f"https://github.com/cognicode-gemini/test-a-{suffix}",
                owner="cognicode-gemini",
                name=f"test-a-{suffix}",
                default_branch="main",
            )
            repo_b = Repository(
                url=f"https://github.com/cognicode-gemini/test-b-{suffix}",
                owner="cognicode-gemini",
                name=f"test-b-{suffix}",
                default_branch="main",
            )
            db.add_all([repo_a, repo_b])
            await db.flush()
            created_repo_ids.extend([repo_a.id, repo_b.id])

            va1 = RepositoryVersion(
                repository_id=repo_a.id,
                commit_sha=f"va1-{suffix}",
                status=VersionStatus.COMPLETED,
                progress_pct=100,
            )
            va2 = RepositoryVersion(
                repository_id=repo_a.id,
                commit_sha=f"va2-{suffix}",
                status=VersionStatus.COMPLETED,
                progress_pct=100,
            )
            vb = RepositoryVersion(
                repository_id=repo_b.id,
                commit_sha=f"vb-{suffix}",
                status=VersionStatus.COMPLETED,
                progress_pct=100,
            )
            db.add_all([va1, va2, vb])
            await db.flush()
            repo_a.active_version_id = va1.id
            repo_b.active_version_id = vb.id

            async def _add_chunk(ver: RepositoryVersion, path: str, sym: str, body: str) -> CodeChunk:
                f = IndexedFile(
                    version_id=ver.id,
                    file_path=path,
                    language="java",
                    sha256=hashlib.sha256(body.encode()).hexdigest(),
                    size_bytes=len(body),
                    line_count=len(body.splitlines()) or 1,
                    content=body,
                    is_important=True,
                )
                db.add(f)
                await db.flush()
                ch = CodeChunk(
                    version_id=ver.id,
                    file_id=f.id,
                    chunk_index=0,
                    language="java",
                    file_path=path,
                    symbol_name=sym,
                    chunk_type="class",
                    start_line=1,
                    end_line=len(body.splitlines()) or 1,
                    content=body,
                    content_hash=compute_chunk_content_hash(path, sym, body),
                    token_count=len(body.split()),
                )
                db.add(ch)
                await db.flush()
                return ch

            pet_body = "public class PetValidator { boolean supports(Class<?> clazz) { return Pet.class.isAssignableFrom(clazz); } }"
            visit_body = "public class VisitController { String processNewVisitForm() { return \"redirect\"; } }"
            await _add_chunk(va1, "owner/PetValidator.java", "PetValidator", pet_body)
            await _add_chunk(va1, "owner/VisitController.java", "VisitController", visit_body)
            # Same chunk hash on version 2 of repo A to test cross-version content-hash cache reuse
            await _add_chunk(va2, "owner/PetValidator.java", "PetValidator", pet_body)
            # Isolated chunk on repo B matching query text
            await _add_chunk(vb, "other/PetValidator.java", "PetValidator", pet_body)
            await db.commit()

            async with httpx.AsyncClient(transport=httpx.MockTransport(mock_gemini)) as http_client:
                gemini = GeminiEmbeddingClient(settings=cfg, http_client=http_client)

                # Pass 1 on va1 embeds 2 new chunks
                s1 = await generate_embeddings_for_version(
                    va1.id, db, settings=cfg, embedder=gemini
                )
                assert s1.newly_embedded == 2
                assert s1.model_name == "gemini-embedding-001"
                calls_after_pass1 = embed_calls

                # Repeat call on va1 reuses all chunks with zero API calls
                s_repeat = await generate_embeddings_for_version(
                    va1.id, db, settings=cfg, embedder=gemini
                )
                assert s_repeat.newly_embedded == 0
                assert s_repeat.reused_from_cache == 2
                assert embed_calls == calls_after_pass1

                # Cross-snapshot va2 with same content_hash + model_name reuses without HTTP calls
                s_v2 = await generate_embeddings_for_version(
                    va2.id, db, settings=cfg, embedder=gemini
                )
                assert s_v2.newly_embedded == 0
                assert s_v2.reused_from_cache == 1
                assert embed_calls == calls_after_pass1

                stored = await db.scalar(
                    select(func.count(Embedding.id)).where(Embedding.version_id == va1.id)
                )
                assert stored == 2

                # Vector & Hybrid RRF queries return PetValidator first and stay isolated to repo_a / va1
                v_hits = await search_vector(
                    repo_a.id, va1.id, "pet validator checks", db, top_k=5, settings=cfg, embedder=gemini
                )
                assert len(v_hits) == 2
                assert v_hits[0].file_path == "owner/PetValidator.java"
                assert all(h.repository_id == repo_a.id and h.version_id == va1.id for h in v_hits)

                h_out = await search_hybrid_rrf(
                    repository_id=repo_a.id,
                    version_id=va1.id,
                    query="pet form validator",
                    db=db,
                    top_k=5,
                    settings=cfg,
                    embedder=gemini,
                    allow_bm25_fallback=False,
                )
                assert h_out.vector_used is True
                assert h_out.results[0].file_path == "owner/PetValidator.java"
                assert h_out.results[0].retrieval_method == "hybrid_rrf"
    finally:
        async with AsyncSessionLocal() as db:
            for rid in created_repo_ids:
                row = await db.scalar(select(Repository).where(Repository.id == rid))
                if row is not None:
                    await db.delete(row)
            await db.commit()
