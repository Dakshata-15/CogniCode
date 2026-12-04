"""AI Code Chat conversation and citation-verified Q&A endpoints."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.explorer import _get_active_version
from app.config import get_settings
from app.database import get_db
from app.models.chat import Conversation, Message
from app.models.repository import Repository
from app.rag.llm_provider import LLMConfigError, LLMGenerationError
from app.rag.service import LLMUnavailableWithEvidenceError, answer_repository_question
from app.schemas.chat import (
    AskQuestionRequest,
    AskQuestionResponse,
    CitationSchema,
    ConversationCreateRequest,
    ConversationResponse,
    MessageResponse,
)

router = APIRouter(prefix="/repositories/{repo_id}/conversations", tags=["chat"])


async def _get_repo_and_conversation(
    repo_id: uuid.UUID,
    conversation_id: uuid.UUID,
    db: AsyncSession,
) -> tuple[Repository, Conversation]:
    repo = await db.scalar(select(Repository).where(Repository.id == repo_id))
    if repo is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Repository not found.")

    conv = await db.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.repository_id == repo_id,
        )
    )
    if conv is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found for this repository.",
        )
    return repo, conv


@router.get("", response_model=list[ConversationResponse])
async def list_conversations(
    repo_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> list[ConversationResponse]:
    """List chat conversations scoped to a repository."""
    repo = await db.scalar(select(Repository).where(Repository.id == repo_id))
    if repo is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Repository not found.")

    rows = list(
        (
            await db.scalars(
                select(Conversation)
                .where(Conversation.repository_id == repo_id)
                .order_by(Conversation.updated_at.desc())
            )
        ).all()
    )
    return [ConversationResponse.model_validate(c) for c in rows]


@router.post("", response_model=ConversationResponse, status_code=status.HTTP_201_CREATED)
async def create_conversation(
    repo_id: uuid.UUID,
    payload: ConversationCreateRequest,
    db: AsyncSession = Depends(get_db),
) -> ConversationResponse:
    """Create a new repository-isolated conversation bound to its active snapshot."""
    version = await _get_active_version(repo_id, db)
    conv = Conversation(
        repository_id=repo_id,
        version_id=version.id,
        title=(payload.title or "").strip() or "New Conversation",
    )
    db.add(conv)
    await db.commit()
    await db.refresh(conv)
    return ConversationResponse.model_validate(conv)


@router.get("/{conversation_id}/messages", response_model=list[MessageResponse])
async def list_messages(
    repo_id: uuid.UUID,
    conversation_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> list[MessageResponse]:
    """Return ordered messages for a repository-scoped conversation."""
    _, conv = await _get_repo_and_conversation(repo_id, conversation_id, db)
    rows = list(
        (
            await db.scalars(
                select(Message)
                .where(Message.conversation_id == conv.id)
                .order_by(Message.created_at.asc())
            )
        ).all()
    )
    return [MessageResponse.model_validate(m) for m in rows]


@router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_conversation(
    repo_id: uuid.UUID,
    conversation_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> None:
    """Delete a conversation and its persisted messages."""
    _, conv = await _get_repo_and_conversation(repo_id, conversation_id, db)
    await db.delete(conv)
    await db.commit()


@router.post("/{conversation_id}/ask", response_model=AskQuestionResponse)
async def ask_question(
    repo_id: uuid.UUID,
    conversation_id: uuid.UUID,
    payload: AskQuestionRequest,
    db: AsyncSession = Depends(get_db),
) -> AskQuestionResponse:
    """Retrieve code evidence, generate a grounded answer via configured LLM, and verify citations."""
    repo, conv = await _get_repo_and_conversation(repo_id, conversation_id, db)
    settings = get_settings()

    try:
        outcome = await answer_repository_question(
            repository=repo,
            conversation=conv,
            question=payload.question,
            db=db,
            top_k=payload.top_k,
            settings=settings,
        )
    except LLMUnavailableWithEvidenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "llm_not_configured",
                "message": str(exc),
                "provider": settings.llm_provider,
                "model": settings.openai_chat_model,
                "retrieval_mode": exc.retrieval_mode,
                "degraded_reason": exc.degraded_reason,
                "retrieved_chunks": [
                    {
                        "file_path": ch.file_path,
                        "symbol_name": ch.symbol_name,
                        "start_line": ch.start_line,
                        "end_line": ch.end_line,
                        "language": ch.language,
                        "score": ch.score,
                        "content": ch.content,
                    }
                    for ch in exc.retrieved_chunks
                ],
            },
        ) from exc
    except LLMConfigError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "llm_not_configured", "message": str(exc)},
        ) from exc
    except LLMGenerationError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={"code": "llm_generation_error", "message": str(exc)},
        ) from exc

    return AskQuestionResponse(
        conversation_id=conv.id,
        user_message=MessageResponse.model_validate(outcome.user_message),
        assistant_message=MessageResponse.model_validate(outcome.assistant_message),
        evidence_status=outcome.verification.evidence_status,
        citations=[CitationSchema.model_validate(c) for c in outcome.verification.verified_citations],
        rejected_citations=outcome.verification.rejected_citations,
        retrieval_mode=outcome.retrieval_mode,
        degraded_reason=outcome.degraded_reason,
        latency_ms=outcome.latency_ms,
    )
