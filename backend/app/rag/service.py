"""Repository-scoped RAG question answering service coordinating retrieval, LLM, and verification."""

from dataclasses import dataclass
import time

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.explorer import _get_active_version
from app.config import Settings, get_settings
from app.models.chat import Conversation, Message
from app.models.enums import MessageRole
from app.models.repository import Repository, RepositoryVersion
from app.rag.llm_provider import LLMProvider, get_llm_provider
from app.rag.prompt_builder import StructuredRAGResponse, build_rag_messages
from app.retrieval.hybrid_rrf import search_hybrid_rrf
from app.retrieval.types import RetrievedChunk
from app.verification.citation_verifier import VerificationResult, verify_rag_response


class LLMUnavailableWithEvidenceError(RuntimeError):
    """Raised when retrieval succeeded but no live LLM provider is configured."""

    def __init__(
        self,
        message: str,
        retrieval_mode: str,
        degraded_reason: str | None,
        retrieved_chunks: list[RetrievedChunk],
    ) -> None:
        super().__init__(message)
        self.retrieval_mode = retrieval_mode
        self.degraded_reason = degraded_reason
        self.retrieved_chunks = retrieved_chunks


@dataclass(slots=True)
class AskAnswerOutcome:
    user_message: Message
    assistant_message: Message
    verification: VerificationResult
    retrieval_mode: str
    degraded_reason: str | None
    latency_ms: float


async def answer_repository_question(
    repository: Repository,
    conversation: Conversation,
    question: str,
    db: AsyncSession,
    top_k: int = 8,
    settings: Settings | None = None,
    llm_provider: LLMProvider | None = None,
) -> AskAnswerOutcome:
    """Run hybrid/BM25 retrieval, grounded LLM generation, independent verification, and DB persistence."""
    cfg = settings or get_settings()
    t0 = time.perf_counter()

    # Resolve repository-isolated snapshot version
    version: RepositoryVersion | None = None
    if conversation.version_id is not None:
        version = await db.scalar(
            select(RepositoryVersion).where(
                RepositoryVersion.id == conversation.version_id,
                RepositoryVersion.repository_id == repository.id,
            )
        )
    if version is None:
        version = await _get_active_version(repository.id, db)
        conversation.version_id = version.id

    # Step 1: Retrieve relevant code chunks (uses BM25 fallback automatically if embeddings unavailable)
    retrieval_outcome = await search_hybrid_rrf(
        repository_id=repository.id,
        version_id=version.id,
        query=question,
        db=db,
        top_k=top_k,
        candidate_k=20,
        settings=cfg,
        allow_bm25_fallback=True,
    )
    retrieval_mode = "hybrid_rrf" if retrieval_outcome.vector_used else "bm25_fallback"

    # Step 2: Check LLM provider readiness before generating any answer
    provider = llm_provider or get_llm_provider(cfg)
    if not provider.is_configured:
        raise LLMUnavailableWithEvidenceError(
            message=(
                f"LLM provider '{provider.provider_name}' is not configured. "
                "Set OPENAI_API_KEY in backend/.env to enable live AI-generated answers."
            ),
            retrieval_mode=retrieval_mode,
            degraded_reason=retrieval_outcome.degraded_reason,
            retrieved_chunks=retrieval_outcome.results,
        )

    # Step 3: Load bounded conversation history
    prior_rows = list(
        (
            await db.scalars(
                select(Message)
                .where(Message.conversation_id == conversation.id)
                .order_by(Message.created_at.asc())
            )
        ).all()
    )
    history_pairs = [(m.role.value, m.content) for m in prior_rows]

    # Step 4: If retrieval returned 0 chunks, abstain immediately without calling LLM
    if not retrieval_outcome.results:
        structured = StructuredRAGResponse(
            answer_markdown=(
                "I could not find any relevant code chunks in the indexed repository snapshot "
                "to answer this question. Try specifying a file name, class, or method identifier."
            ),
            abstained=True,
            abstention_reason="No matching code chunks retrieved from the active repository snapshot.",
            claims=[],
        )
    else:
        prompt_messages = build_rag_messages(
            question=question,
            repo_slug=f"{repository.owner}/{repository.name}",
            commit_sha=version.commit_sha,
            chunks=retrieval_outcome.results,
            history=history_pairs,
        )
        raw_result = await provider.generate_json(prompt_messages, StructuredRAGResponse)
        structured = (
            raw_result
            if isinstance(raw_result, StructuredRAGResponse)
            else StructuredRAGResponse.model_validate(raw_result)
        )

    # Step 5: Independent citation verification
    verification = await verify_rag_response(
        version_id=version.id,
        structured=structured,
        retrieved_chunks=retrieval_outcome.results,
        db=db,
    )

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    # Step 6: Persist user + verified assistant messages
    user_msg = Message(
        conversation_id=conversation.id,
        role=MessageRole.USER,
        content=question,
    )
    assistant_msg = Message(
        conversation_id=conversation.id,
        role=MessageRole.ASSISTANT,
        content=verification.answer_markdown,
        evidence_status=verification.evidence_status,
        citations_json=verification.verified_citations,
        retrieval_debug_json={
            "retrieval_mode": retrieval_mode,
            "degraded_reason": retrieval_outcome.degraded_reason,
            "retrieved_chunks_count": len(retrieval_outcome.results),
            "rejected_citations": verification.rejected_citations,
            "verified_claims_count": verification.verified_claims_count,
            "total_claims_count": verification.total_claims_count,
            "provider": provider.provider_name,
            "model": provider.model_name,
            "latency_ms": elapsed_ms,
        },
    )
    if len(prior_rows) == 0 and conversation.title == "New Conversation":
        conversation.title = question.strip()[:80]

    db.add_all([user_msg, assistant_msg])
    await db.commit()
    await db.refresh(user_msg)
    await db.refresh(assistant_msg)

    return AskAnswerOutcome(
        user_message=user_msg,
        assistant_message=assistant_msg,
        verification=verification,
        retrieval_mode=retrieval_mode,
        degraded_reason=retrieval_outcome.degraded_reason,
        latency_ms=elapsed_ms,
    )
