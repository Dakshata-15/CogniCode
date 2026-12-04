"""Unit tests for code tokenizer, RRF fusion, embedding error handling, and benchmark metrics."""

from types import SimpleNamespace
import uuid

import httpx
from openai import RateLimitError
import pytest

from app.config import Settings
from app.embeddings.openai_embedder import (
    EmbeddingConfigError,
    EmbeddingGenerationError,
    OpenAIEmbeddingClient,
)
from app.evaluation.metrics import (
    compute_recall_at_k,
    compute_reciprocal_rank,
    deduplicated_file_ranking,
)
from app.retrieval.hybrid_rrf import fuse_reciprocal_rank
from app.retrieval.tokenizer import tokenize_code_text
from app.retrieval.types import RetrievedChunk


def _chunk(cid: uuid.UUID, path: str, symbol: str, score: float, method: str) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=cid,
        repository_id=uuid.uuid4(),
        version_id=uuid.uuid4(),
        file_path=path,
        language="java",
        symbol_name=symbol,
        chunk_type="method",
        start_line=10,
        end_line=25,
        content=f"public void {symbol}() {{}}",
        score=score,
        retrieval_method=method,
        bm25_score=score if method == "bm25" else None,
        vector_score=score if method == "vector" else None,
    )


def test_code_tokenizer_handles_camel_and_snake_case() -> None:
    tokens = tokenize_code_text("OrderController.process_order_item getOrderById")
    assert "ordercontroller" in tokens
    assert "controller" in tokens
    assert "process_order_item" in tokens
    assert "process" in tokens
    assert "getorderbyid" in tokens
    assert "order" in tokens


def test_rrf_fuses_and_deduplicates_chunks() -> None:
    c1, c2, c3 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    bm25_hits = [
        _chunk(c1, "OrderController.java", "placeOrder", 4.2, "bm25"),
        _chunk(c2, "OrderService.java", "saveOrder", 3.1, "bm25"),
    ]
    vector_hits = [
        _chunk(c3, "PaymentService.java", "charge", 0.91, "vector"),
        _chunk(c1, "OrderController.java", "placeOrder", 0.89, "vector"),
    ]

    fused = fuse_reciprocal_rank(bm25_hits, vector_hits, top_k=10, rrf_k=60)
    assert len(fused) == 3  # Deduplicated by chunk_id
    # c1 appears in both lists so it must outrank c2 and c3
    assert fused[0].chunk_id == c1
    assert fused[0].bm25_rank == 1
    assert fused[0].vector_rank == 2
    assert fused[0].retrieval_method == "hybrid_rrf"
    assert fused[0].start_line == 10 and fused[0].end_line == 25


def test_missing_openai_key_raises_config_error() -> None:
    settings = Settings(openai_api_key="your_openai_api_key_here")
    with pytest.raises(EmbeddingConfigError):
        OpenAIEmbeddingClient(settings=settings)


@pytest.mark.asyncio
async def test_embedding_retries_on_rate_limit_and_validates_dimensions() -> None:
    req = httpx.Request("POST", "https://api.openai.com/v1/embeddings")
    resp_429 = httpx.Response(429, request=req)

    class FlakyClient:
        def __init__(self) -> None:
            self.calls = 0
            self.embeddings = self

        async def create(self, **kwargs):  # noqa: ANN003
            self.calls += 1
            if self.calls == 1:
                raise RateLimitError("rate limited", response=resp_429, body=None)
            return SimpleNamespace(
                data=[SimpleNamespace(index=0, embedding=[0.1] * 1536)]
            )

    settings = Settings(openai_api_key="sk-test-real-looking-placeholder", embedding_dimensions=1536)
    client = OpenAIEmbeddingClient(settings=settings, client=FlakyClient())  # type: ignore[arg-type]
    vectors = await client.embed_texts(["hello"])
    assert len(vectors) == 1
    assert len(vectors[0]) == 1536

    class WrongDimClient:
        def __init__(self) -> None:
            self.embeddings = self

        async def create(self, **kwargs):  # noqa: ANN003
            return SimpleNamespace(data=[SimpleNamespace(index=0, embedding=[0.1] * 512)])

    bad_client = OpenAIEmbeddingClient(settings=settings, client=WrongDimClient())  # type: ignore[arg-type]
    with pytest.raises(EmbeddingGenerationError, match="dimension mismatch"):
        await bad_client.embed_texts(["hello"])


def test_retrieval_metrics_recall_and_mrr() -> None:
    retrieved = ["A.java", "A.java", "B.java", "C.java", "D.java", "E.java"]
    assert deduplicated_file_ranking(retrieved) == ["A.java", "B.java", "C.java", "D.java", "E.java"]
    assert compute_recall_at_k(retrieved, ["B.java", "Z.java"], k=5) == 0.5
    assert compute_reciprocal_rank(retrieved, ["C.java"]) == pytest.approx(1.0 / 3.0)
    assert compute_reciprocal_rank(retrieved, ["Missing.java"]) == 0.0
