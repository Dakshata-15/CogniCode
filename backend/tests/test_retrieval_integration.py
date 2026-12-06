"""Phase 3 integration tests: BM25, pgvector cosine search, RRF, version isolation, and Search APIs."""

import hashlib
import math
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import select

from app.config import Settings
from app.database.session import AsyncSessionLocal, check_database_health
from app.embeddings.openai_embedder import (
    compute_chunk_content_hash,
    generate_embeddings_for_version,
)
from app.main import app
from app.models.enums import VersionStatus
from app.models.repository import (
    CodeChunk,
    Embedding,
    IndexedFile,
    Repository,
    RepositoryVersion,
)
from app.retrieval.bm25_retriever import invalidate_bm25_cache, search_bm25
from app.retrieval.hybrid_rrf import search_hybrid_rrf
from app.retrieval.vector_retriever import search_vector_by_embedding


def _basis_vector(dim_index: int, secondary_index: int | None = None, secondary_weight: float = 0.0) -> list[float]:
    vec = [0.0] * 1536
    vec[dim_index] = 1.0
    if secondary_index is not None:
        vec[secondary_index] = secondary_weight
    norm = math.sqrt(sum(v * v for v in vec))
    return [v / norm for v in vec]


@pytest.mark.asyncio
async def test_bm25_pgvector_hybrid_isolation_and_api(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.api.retrieval.get_settings", lambda: Settings(openai_api_key=""))
    health = await check_database_health()
    if not (health.connected and health.pgvector_enabled):
        pytest.skip("PostgreSQL with pgvector not connected.")

    suffix = uuid.uuid4().hex[:8]
    created_repo_ids: list[uuid.UUID] = []

    try:
        async with AsyncSessionLocal() as db:
            # Repo A with two isolated versions (v1 old, v2 active)
            repo_a = Repository(
                url=f"https://github.com/cognicode-verify/phase3-a-{suffix}",
                owner="cognicode-verify",
                name=f"phase3-a-{suffix}",
                default_branch="main",
            )
            db.add(repo_a)
            await db.flush()
            created_repo_ids.append(repo_a.id)

            v1 = RepositoryVersion(
                repository_id=repo_a.id,
                commit_sha=f"old-{suffix}",
                status=VersionStatus.COMPLETED,
                progress_pct=100,
            )
            v2 = RepositoryVersion(
                repository_id=repo_a.id,
                commit_sha=f"new-{suffix}",
                status=VersionStatus.COMPLETED,
                progress_pct=100,
            )
            db.add_all([v1, v2])
            await db.flush()
            repo_a.active_version_id = v2.id

            # Repo B to prove cross-repository isolation
            repo_b = Repository(
                url=f"https://github.com/cognicode-verify/phase3-b-{suffix}",
                owner="cognicode-verify",
                name=f"phase3-b-{suffix}",
                default_branch="main",
            )
            db.add(repo_b)
            await db.flush()
            created_repo_ids.append(repo_b.id)
            vb = RepositoryVersion(
                repository_id=repo_b.id,
                commit_sha=f"b-{suffix}",
                status=VersionStatus.COMPLETED,
                progress_pct=100,
            )
            db.add(vb)
            await db.flush()
            repo_b.active_version_id = vb.id

            async def add_file_chunk(
                version: RepositoryVersion,
                path: str,
                symbol: str,
                content: str,
                vector: list[float] | None,
            ) -> CodeChunk:
                f = IndexedFile(
                    version_id=version.id,
                    file_path=path,
                    language="python",
                    sha256=hashlib.sha256(content.encode()).hexdigest(),
                    size_bytes=len(content),
                    line_count=len(content.splitlines()) or 1,
                    content=content,
                    is_important=True,
                )
                db.add(f)
                await db.flush()
                ch = CodeChunk(
                    version_id=version.id,
                    file_id=f.id,
                    chunk_index=0,
                    language="python",
                    file_path=path,
                    symbol_name=symbol,
                    chunk_type="function",
                    start_line=1,
                    end_line=4,
                    content=content,
                    content_hash=compute_chunk_content_hash(path, symbol, content),
                    token_count=len(content.split()),
                )
                db.add(ch)
                await db.flush()
                if vector is not None:
                    db.add(
                        Embedding(
                            chunk_id=ch.id,
                            version_id=version.id,
                            model_name="text-embedding-3-small",
                            embedding=vector,
                        )
                    )
                return ch

            # v1 has legacyDeprecatedMarker (must NOT leak into v2 searches)
            await add_file_chunk(
                v1,
                "legacy/old_auth.py",
                "legacyDeprecatedMarker",
                "def legacyDeprecatedMarker():\n    return 'old'\n",
                _basis_vector(10),
            )
            # v2 has payment & auth chunks
            ch_pay = await add_file_chunk(
                v2,
                "app/services/payment_service.py",
                "processStripeCheckout",
                "def processStripeCheckout(order_id, amount):\n    # Validates card payment and charges customer\n    return True\n",
                _basis_vector(0, 1, 0.25),
            )
            ch_auth = await add_file_chunk(
                v2,
                "app/api/auth.py",
                "verifyJwtSession",
                "def verifyJwtSession(token):\n    # Checks bearer token signature\n    return {'user': 1}\n",
                _basis_vector(2),
            )
            # Repo B has a matching identifier that must NOT appear in Repo A queries
            await add_file_chunk(
                vb,
                "other/secret.py",
                "processStripeCheckout",
                "def processStripeCheckout():\n    return 'repo_b'\n",
                _basis_vector(0),
            )

            await db.commit()
            invalidate_bm25_cache()

            # 1. BM25 exact identifier + repository/version isolation
            bm25_hits = await search_bm25(repo_a.id, v2.id, "processStripeCheckout", db, top_k=5)
            assert len(bm25_hits) >= 1
            assert bm25_hits[0].chunk_id == ch_pay.id
            assert all(h.version_id == v2.id and h.repository_id == repo_a.id for h in bm25_hits)
            assert not await search_bm25(repo_a.id, v2.id, "legacyDeprecatedMarker", db, top_k=5)

            # 2. pgvector cosine similarity retrieval + isolation
            vec_hits = await search_vector_by_embedding(
                repo_a.id, v2.id, _basis_vector(0), db, top_k=5
            )
            assert len(vec_hits) == 2
            assert vec_hits[0].chunk_id == ch_pay.id
            assert vec_hits[0].vector_score is not None and vec_hits[0].vector_score > vec_hits[1].vector_score
            assert all(h.version_id == v2.id for h in vec_hits)

            # 3. Hybrid RRF with stubbed embedder
            class StubEmbedder:
                async def embed_texts(self, texts: list[str]) -> list[list[float]]:
                    return [_basis_vector(0) for _ in texts]

            hybrid = await search_hybrid_rrf(
                repository_id=repo_a.id,
                version_id=v2.id,
                query="charge customer card payment",
                db=db,
                top_k=5,
                embedder=StubEmbedder(),  # type: ignore[arg-type]
                allow_bm25_fallback=False,
            )
            assert hybrid.vector_used is True
            assert hybrid.results[0].chunk_id == ch_pay.id
            assert hybrid.results[0].retrieval_method == "hybrid_rrf"

            # 4. Unchanged chunk embedding reuse (re-running embedder skips OpenAI call)
            class NeverCalledEmbedder:
                async def embed_texts(self, texts: list[str]) -> list[list[float]]:
                    raise AssertionError("OpenAI embedder should not be called when chunks already embedded!")

            summary = await generate_embeddings_for_version(
                version_id=v2.id,
                db=db,
                settings=Settings(openai_api_key="sk-test-reuse", embedding_dimensions=1536),
                embedder=NeverCalledEmbedder(),  # type: ignore[arg-type]
            )
            assert summary.newly_embedded == 0
            assert summary.reused_from_cache == 2

            # 5. Live Retrieval HTTP API validation & graceful missing-API-key handling
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                bm25_resp = await client.post(
                    f"/api/v1/repositories/{repo_a.id}/search/bm25",
                    json={"query": "verifyJwtSession", "top_k": 5},
                )
                assert bm25_resp.status_code == 200
                body = bm25_resp.json()
                assert body["results"][0]["chunk_id"] == str(ch_auth.id)

                # Empty query rejected by Pydantic
                bad_resp = await client.post(
                    f"/api/v1/repositories/{repo_a.id}/search/bm25",
                    json={"query": "", "top_k": 5},
                )
                assert bad_resp.status_code == 422

                # Vector search without OpenAI key returns 503 cleanly (no fake results)
                vec_resp = await client.post(
                    f"/api/v1/repositories/{repo_a.id}/search/vector",
                    json={"query": "how is payment charged?", "top_k": 5},
                )
                assert vec_resp.status_code == 503

                # Hybrid search without OpenAI key degrades explicitly to BM25 with degraded_reason
                hyb_resp = await client.post(
                    f"/api/v1/repositories/{repo_a.id}/search/hybrid",
                    json={"query": "verifyJwtSession", "top_k": 5},
                )
                assert hyb_resp.status_code == 200
                hyb_body = hyb_resp.json()
                assert hyb_body["vector_used"] is False
                assert hyb_body["degraded_reason"] is not None
                assert hyb_body["results"][0]["chunk_id"] == str(ch_auth.id)
    finally:
        invalidate_bm25_cache()
        async with AsyncSessionLocal() as db:
            for rid in created_repo_ids:
                row = await db.scalar(select(Repository).where(Repository.id == rid))
                if row is not None:
                    await db.delete(row)
            await db.commit()
