"""Independent citation verifier validating file existence, line bounds, snippet fidelity, and claim support."""

from dataclasses import dataclass, field
from difflib import SequenceMatcher
import re
from typing import Any
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import EvidenceStatus
from app.models.repository import IndexedFile
from app.rag.prompt_builder import ProposedCitation, StructuredRAGResponse
from app.retrieval.tokenizer import tokenize_code_text
from app.retrieval.types import RetrievedChunk

_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "when", "where",
    "which", "what", "does", "are", "was", "were", "has", "have", "been", "how",
    "file", "class", "method", "function", "code", "uses", "used", "using", "line",
    "lines", "defined", "implements", "handles", "returns", "called", "via",
}


def _normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _meaningful_tokens(text: str) -> set[str]:
    return {t for t in tokenize_code_text(text) if len(t) >= 3 and t not in _STOPWORDS}


@dataclass(frozen=True, slots=True)
class VerifiedCitation:
    file_path: str
    start_line: int
    end_line: int
    quoted_snippet: str
    explanation: str
    claim_statement: str
    claim_type: str
    verified: bool = True


@dataclass(frozen=True, slots=True)
class RejectedCitation:
    file_path: str
    start_line: int
    end_line: int
    reason: str
    claim_statement: str


@dataclass(slots=True)
class VerificationResult:
    evidence_status: EvidenceStatus
    answer_markdown: str
    verified_citations: list[dict[str, Any]] = field(default_factory=list)
    rejected_citations: list[dict[str, Any]] = field(default_factory=list)
    verified_claims_count: int = 0
    total_claims_count: int = 0
    abstention_suggested_followup: str | None = None


def _matches_source_slice(quoted_snippet: str, actual_slice: str) -> bool:
    norm_quote = _normalize_ws(quoted_snippet)
    norm_actual = _normalize_ws(actual_slice)
    if not norm_quote or not norm_actual:
        return False
    if norm_quote in norm_actual or norm_actual in norm_quote:
        return True
    ratio = SequenceMatcher(None, norm_quote, norm_actual).ratio()
    if ratio >= 0.72:
        return True
    q_tokens = set(tokenize_code_text(norm_quote))
    a_tokens = set(tokenize_code_text(norm_actual))
    if not q_tokens:
        return False
    return (len(q_tokens & a_tokens) / len(q_tokens)) >= 0.8


def _overlaps_retrieved_chunks(
    citation: ProposedCitation,
    retrieved_chunks: list[RetrievedChunk],
) -> bool:
    for ch in retrieved_chunks:
        if ch.file_path == citation.file_path:
            if ch.start_line <= citation.end_line and ch.end_line >= citation.start_line:
                return True
    return False


def _supports_claim(
    claim_statement: str,
    file_path: str,
    actual_slice: str,
) -> bool:
    """Verify the cited source lines contain tokens relevant to the claim statement itself."""
    claim_tokens = _meaningful_tokens(claim_statement)
    if not claim_tokens:
        return True
    evidence_tokens = _meaningful_tokens(actual_slice) | _meaningful_tokens(file_path)
    overlap = claim_tokens & evidence_tokens
    return len(overlap) >= 1


async def verify_rag_response(
    version_id: uuid.UUID,
    structured: StructuredRAGResponse,
    retrieved_chunks: list[RetrievedChunk],
    db: AsyncSession,
) -> VerificationResult:
    """Independently verify every LLM claim & citation against PostgreSQL indexed_files."""
    if structured.abstained or not retrieved_chunks:
        reason = (
            structured.abstention_reason
            or "Insufficient repository evidence was retrieved to answer this question reliably."
        )
        return VerificationResult(
            evidence_status=EvidenceStatus.INSUFFICIENT_EVIDENCE,
            answer_markdown=(
                f"{structured.answer_markdown}\n\n"
                if structured.answer_markdown.strip()
                else f"I cannot answer this reliably from the indexed repository snapshot: {reason}"
            ).strip(),
            abstention_suggested_followup="Try naming a specific class, endpoint path, or module in your question.",
        )

    cited_paths = {
        cit.file_path
        for claim in structured.claims
        for cit in claim.citations
    }
    files_by_path: dict[str, IndexedFile] = {}
    if cited_paths:
        rows = list(
            (
                await db.scalars(
                    select(IndexedFile).where(
                        IndexedFile.version_id == version_id,
                        IndexedFile.file_path.in_(cited_paths),
                    )
                )
            ).all()
        )
        files_by_path = {f.file_path: f for f in rows}

    verified_list: list[dict[str, Any]] = []
    rejected_list: list[dict[str, Any]] = []
    verified_claims = 0
    unsupported_claims = 0
    has_inference_claim = False

    for claim in structured.claims:
        if claim.claim_type == "REASONABLE_INFERENCE":
            has_inference_claim = True

        claim_has_valid_cit = False
        if not claim.citations:
            if claim.claim_type == "VERIFIED_FACT":
                unsupported_claims += 1
            continue

        for cit in claim.citations:
            file_row = files_by_path.get(cit.file_path)
            if file_row is None:
                rejected_list.append(
                    {
                        "file_path": cit.file_path,
                        "start_line": cit.start_line,
                        "end_line": cit.end_line,
                        "reason": "file_not_in_snapshot",
                        "claim_statement": claim.statement,
                    }
                )
                continue

            if cit.start_line < 1 or cit.end_line < cit.start_line or cit.end_line > file_row.line_count:
                rejected_list.append(
                    {
                        "file_path": cit.file_path,
                        "start_line": cit.start_line,
                        "end_line": cit.end_line,
                        "reason": f"line_range_out_of_bounds (1..{file_row.line_count})",
                        "claim_statement": claim.statement,
                    }
                )
                continue

            if not _overlaps_retrieved_chunks(cit, retrieved_chunks):
                rejected_list.append(
                    {
                        "file_path": cit.file_path,
                        "start_line": cit.start_line,
                        "end_line": cit.end_line,
                        "reason": "not_in_retrieved_evidence",
                        "claim_statement": claim.statement,
                    }
                )
                continue

            lines = file_row.content.splitlines()
            actual_slice = "\n".join(lines[cit.start_line - 1 : cit.end_line])
            if not _matches_source_slice(cit.quoted_snippet, actual_slice):
                rejected_list.append(
                    {
                        "file_path": cit.file_path,
                        "start_line": cit.start_line,
                        "end_line": cit.end_line,
                        "reason": "snippet_mismatch",
                        "claim_statement": claim.statement,
                    }
                )
                continue

            if not _supports_claim(claim.statement, cit.file_path, actual_slice):
                rejected_list.append(
                    {
                        "file_path": cit.file_path,
                        "start_line": cit.start_line,
                        "end_line": cit.end_line,
                        "reason": "citation_does_not_support_claim",
                        "claim_statement": claim.statement,
                    }
                )
                continue

            claim_has_valid_cit = True
            verified_list.append(
                {
                    "file_path": cit.file_path,
                    "start_line": cit.start_line,
                    "end_line": cit.end_line,
                    "quoted_snippet": actual_slice,
                    "explanation": cit.explanation,
                    "claim_statement": claim.statement,
                    "claim_type": claim.claim_type,
                    "verified": True,
                }
            )

        if claim_has_valid_cit:
            verified_claims += 1
        elif claim.claim_type == "VERIFIED_FACT":
            unsupported_claims += 1

    total_claims = len(structured.claims)
    if not verified_list:
        return VerificationResult(
            evidence_status=EvidenceStatus.INSUFFICIENT_EVIDENCE,
            answer_markdown=(
                "Insufficient repository evidence: none of the proposed claims could be "
                "verified against the indexed source files and retrieved code chunks. "
                "Try asking about a specific class, method, or file path."
            ),
            verified_citations=[],
            rejected_citations=rejected_list,
            verified_claims_count=0,
            total_claims_count=total_claims,
            abstention_suggested_followup="Specify a class name, endpoint, or file path from the Repository Explorer.",
        )

    if rejected_list or unsupported_claims > 0 or has_inference_claim:
        status = EvidenceStatus.PARTIALLY_VERIFIED
    else:
        status = EvidenceStatus.VERIFIED

    return VerificationResult(
        evidence_status=status,
        answer_markdown=structured.answer_markdown,
        verified_citations=verified_list,
        rejected_citations=rejected_list,
        verified_claims_count=verified_claims,
        total_claims_count=total_claims,
    )
