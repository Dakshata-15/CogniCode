"""Reproducible Phase 8 evaluation and performance benchmarking suite for CogniCode."""

import asyncio
from datetime import datetime, timezone
import hashlib
import math
from pathlib import Path
import subprocess
import tempfile
import time
from typing import Any
import uuid

from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.architecture.graph_builder import build_architecture_graph
from app.config import Settings, get_settings
from app.database.session import AsyncSessionLocal, check_database_health
from app.embeddings.openai_embedder import compute_chunk_content_hash
from app.evaluation.metrics import (
    compute_recall_at_k,
    compute_reciprocal_rank,
    deduplicated_file_ranking,
)
from app.evaluation.runner import seed_questions_from_file
from app.impact_analysis.analyzer import analyze_change_impact
from app.ingestion.pipeline import run_ingestion_job
from app.main import app
from app.models.benchmark import BenchmarkQuestion
from app.models.chat import Conversation
from app.models.enums import EvidenceStatus, SyncStatus, SyncTriggerType, VersionStatus
from app.models.repository import (
    CodeChunk,
    Embedding,
    IndexedFile,
    Repository,
    RepositoryVersion,
)
from app.models.sync import RepositorySyncEvent
from app.rag.llm_provider import get_llm_provider
from app.rag.prompt_builder import ProposedCitation, ProposedClaim, StructuredRAGResponse
from app.rag.service import answer_repository_question
from app.retrieval.bm25_retriever import invalidate_bm25_cache, search_bm25
from app.retrieval.hybrid_rrf import fuse_reciprocal_rank, search_hybrid_rrf
from app.retrieval.types import RetrievedChunk
from app.retrieval.vector_retriever import (
    VectorUnavailableError,
    count_version_embeddings,
    search_vector,
    search_vector_by_embedding,
)
from app.sync import service as sync_service
from app.verification.citation_verifier import verify_rag_response


def _percentile(values: list[float], pct: float) -> float:
    """Return nearest-rank percentile in milliseconds for a non-empty list."""
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return round(ordered[idx], 2)


def _basis_vector(dim_a: int, dim_b: int | None = None, weight_b: float = 0.0) -> list[float]:
    vec = [0.0] * 1536
    vec[dim_a] = 1.0
    if dim_b is not None:
        vec[dim_b] = weight_b
    norm = math.sqrt(sum(v * v for v in vec))
    return [v / norm for v in vec]


def _run_git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _init_git_repo(repo_dir: Path, files: dict[str, str], message: str) -> str:
    repo_dir.mkdir(parents=True, exist_ok=True)
    _run_git(repo_dir, "init", "-b", "main")
    _run_git(repo_dir, "config", "user.email", "benchmark@cognicode.local")
    _run_git(repo_dir, "config", "user.name", "CogniCode Benchmark")
    for rel, content in files.items():
        target = repo_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    _run_git(repo_dir, "add", ".")
    _run_git(repo_dir, "commit", "-m", message)
    return _run_git(repo_dir, "rev-parse", "HEAD")


async def _find_petclinic_repo(db: AsyncSession) -> tuple[Repository, RepositoryVersion] | None:
    repo = await db.scalar(
        select(Repository).where(
            Repository.owner == "spring-projects",
            Repository.name == "spring-petclinic",
        )
    )
    if repo is None or repo.active_version_id is None:
        return None
    version = await db.scalar(
        select(RepositoryVersion).where(RepositoryVersion.id == repo.active_version_id)
    )
    if version is None:
        return None
    return repo, version


async def evaluate_live_petclinic_retrieval(
    db: AsyncSession,
    questions_path: Path,
) -> dict[str, Any]:
    """Measure live Spring Petclinic BM25 metrics (Recall@5, Recall@10, MRR, cold/warm latency)."""
    found = await _find_petclinic_repo(db)
    if found is None:
        return {
            "status": "UNAVAILABLE",
            "reason": "spring-projects/spring-petclinic is not currently indexed in PostgreSQL.",
        }

    repo, version = found
    await seed_questions_from_file(db, questions_path)
    questions = list(
        (
            await db.scalars(
                select(BenchmarkQuestion)
                .where(BenchmarkQuestion.repo_slug == f"{repo.owner}/{repo.name}")
                .order_by(BenchmarkQuestion.created_at.asc())
            )
        ).all()
    )
    if not questions:
        return {
            "status": "UNAVAILABLE",
            "reason": "No active benchmark questions found for spring-projects/spring-petclinic.",
        }

    invalidate_bm25_cache(version.id)
    recalls_5: list[float] = []
    recalls_10: list[float] = []
    rrs: list[float] = []
    latencies: list[float] = []
    misses: list[dict[str, Any]] = []

    for idx, q in enumerate(questions):
        t0 = time.perf_counter()
        hits = await search_bm25(
            repository_id=repo.id,
            version_id=version.id,
            query=q.question,
            db=db,
            top_k=10,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        retrieved_files = [h.file_path for h in hits]
        r5 = compute_recall_at_k(retrieved_files, q.ground_truth_files, k=5)
        r10 = compute_recall_at_k(retrieved_files, q.ground_truth_files, k=10)
        rr = compute_reciprocal_rank(retrieved_files, q.ground_truth_files)

        recalls_5.append(r5)
        recalls_10.append(r10)
        rrs.append(rr)
        latencies.append(elapsed_ms)
        if r5 < 1.0:
            misses.append(
                {
                    "question": q.question,
                    "ground_truth_files": q.ground_truth_files,
                    "top_5_files": deduplicated_file_ranking(retrieved_files)[:5],
                    "recall_at_5": round(r5, 4),
                    "recall_at_10": round(r10, 4),
                }
            )

    embeddings_count = await count_version_embeddings(version.id, db)
    warm_latencies = latencies[1:] if len(latencies) > 1 else latencies

    cfg = get_settings()
    live_modes: dict[str, Any] = {}
    if embeddings_count > 0 and cfg.embedding_configured:
        for mode_name in ("vector", "hybrid_rrf"):
            m_r5: list[float] = []
            m_r10: list[float] = []
            m_rrs: list[float] = []
            m_lats: list[float] = []
            m_misses: list[dict[str, Any]] = []
            mode_error: str | None = None

            for q in questions:
                t0 = time.perf_counter()
                try:
                    if mode_name == "vector":
                        hits = await search_vector(
                            repository_id=repo.id,
                            version_id=version.id,
                            query=q.question,
                            db=db,
                            top_k=10,
                            settings=cfg,
                        )
                    else:
                        outcome = await search_hybrid_rrf(
                            repository_id=repo.id,
                            version_id=version.id,
                            query=q.question,
                            db=db,
                            top_k=10,
                            candidate_k=20,
                            rrf_k=60,
                            settings=cfg,
                            allow_bm25_fallback=False,
                        )
                        hits = outcome.results
                except Exception as exc:  # noqa: BLE001
                    mode_error = str(exc)[:300]
                    break

                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                retrieved_files = [h.file_path for h in hits]
                r5 = compute_recall_at_k(retrieved_files, q.ground_truth_files, k=5)
                r10 = compute_recall_at_k(retrieved_files, q.ground_truth_files, k=10)
                rr = compute_reciprocal_rank(retrieved_files, q.ground_truth_files)

                m_r5.append(r5)
                m_r10.append(r10)
                m_rrs.append(rr)
                m_lats.append(elapsed_ms)
                if r5 < 1.0:
                    m_misses.append(
                        {
                            "question": q.question,
                            "ground_truth_files": q.ground_truth_files,
                            "top_5_files": deduplicated_file_ranking(retrieved_files)[:5],
                            "recall_at_5": round(r5, 4),
                            "recall_at_10": round(r10, 4),
                        }
                    )

            if mode_error is not None:
                live_modes[mode_name] = {"status": "ERROR", "reason": mode_error}
            else:
                live_modes[mode_name] = {
                    "status": "MEASURED",
                    "recall_at_5": round(sum(m_r5) / len(m_r5), 4),
                    "recall_at_10": round(sum(m_r10) / len(m_r10), 4),
                    "mrr": round(sum(m_rrs) / len(m_rrs), 4),
                    "avg_latency_ms": round(sum(m_lats) / len(m_lats), 2),
                    "p95_latency_ms": _percentile(m_lats, 95),
                    "misses_count": len(m_misses),
                    "misses": m_misses[:5],
                }
    else:
        live_modes["status"] = "UNAVAILABLE"
        live_modes["reason"] = (
            "Snapshot has 0 stored pgvector embeddings or no embedding provider key configured."
        )

    return {
        "status": "MEASURED",
        "kind": "LIVE_REPOSITORY",
        "repository": f"{repo.owner}/{repo.name}",
        "commit_sha": version.commit_sha,
        "questions_count": len(questions),
        "embeddings_count": embeddings_count,
        "embedding_provider": cfg.resolved_embedding_provider if embeddings_count > 0 else None,
        "embedding_model": cfg.resolved_embedding_model if embeddings_count > 0 else None,
        "bm25": {
            "recall_at_5": round(sum(recalls_5) / len(recalls_5), 4),
            "recall_at_10": round(sum(recalls_10) / len(recalls_10), 4),
            "mrr": round(sum(rrs) / len(rrs), 4),
            "cold_first_query_ms": round(latencies[0], 2),
            "warm_avg_latency_ms": round(sum(warm_latencies) / len(warm_latencies), 2),
            "warm_p95_latency_ms": _percentile(warm_latencies, 95),
            "avg_latency_ms": round(sum(latencies) / len(latencies), 2),
            "misses_count": len(misses),
            "misses": misses[:5],
        },
        "vector_and_hybrid_live": live_modes,
    }


async def evaluate_controlled_hybrid_retrieval() -> dict[str, Any]:
    """Compare BM25, pgvector cosine, and Hybrid RRF on an isolated controlled fixture repo."""
    suffix = uuid.uuid4().hex[:8]
    repo_id: uuid.UUID | None = None

    docs = [
        (
            "app/billing/stripe_gateway.py",
            "chargeCustomerCard",
            "def chargeCustomerCard(acct_id, cents):\n    # Execute merchant processor settlement and store ledger receipt\n    return post_ledger_entry(acct_id, cents)\n",
            _basis_vector(0, 1, 0.30),
        ),
        (
            "app/auth/jwt_guard.py",
            "verifyBearerJwt",
            "def verifyBearerJwt(header_value):\n    # Validate bearer token signature and session claims\n    return decode_claims(header_value)\n",
            _basis_vector(2, 3, 0.25),
        ),
        (
            "app/sync/delta_engine.py",
            "reconcileCommitDiff",
            "def reconcileCommitDiff(old_sha, new_sha):\n    # Update changed source snapshots incrementally\n    return compute_changed_paths(old_sha, new_sha)\n",
            _basis_vector(4),
        ),
        (
            "app/graph/impact_bfs.py",
            "traverseReverseGraph",
            "def traverseReverseGraph(node_id):\n    # Walk reverse adjacency edges recursively\n    return collect_callers(node_id)\n",
            _basis_vector(5),
        ),
        (
            "app/webhooks/hmac_check.py",
            "validateHubSignature",
            "def validateHubSignature(secret, raw_body, header):\n    # Constant time HMAC verification against webhook forgery\n    return compare_digest_sha256(secret, raw_body, header)\n",
            _basis_vector(6),
        ),
        (
            "app/parsing/java_mapper.py",
            "extractSpringAnnotations",
            "def extractSpringAnnotations(ast_root):\n    # Detect RestController RequestMapping and Repository stereotypes\n    return collect_spring_nodes(ast_root)\n",
            _basis_vector(7),
        ),
        (
            "app/rag/citation_guard.py",
            "enforceLineGrounding",
            "def enforceLineGrounding(claims, source_files):\n    # Inspect AST line slices for answer verification\n    return filter_grounded_claims(claims, source_files)\n",
            _basis_vector(8),
        ),
        (
            "app/api/health_probe.py",
            "checkReadinessProbe",
            "def checkReadinessProbe(db):\n    # Check database connectivity and vector extension status\n    return run_select_one(db)\n",
            _basis_vector(9),
        ),
    ]

    queries = [
        # Exact identifier (favors BM25, misses pure unaligned vector)
        ("Where is reconcileCommitDiff implemented?", "app/sync/delta_engine.py", _basis_vector(15)),
        # Semantic paraphrase (zero lexical token overlap, favors vector)
        ("How are card payments billed to customers?", "app/billing/stripe_gateway.py", _basis_vector(0)),
        # Exact webhook helper (favors BM25)
        ("validateHubSignature constant time check", "app/webhooks/hmac_check.py", _basis_vector(16)),
        # Conceptual dependency blast radius (zero lexical overlap, favors vector)
        ("How do we find downstream modules affected by a change?", "app/graph/impact_bfs.py", _basis_vector(5)),
        # Mixed identity verification
        ("verifyBearerJwt session claims", "app/auth/jwt_guard.py", _basis_vector(2)),
        # Grounding verification semantic match (zero lexical overlap, favors vector)
        ("How are hallucinated line numbers caught?", "app/rag/citation_guard.py", _basis_vector(8)),
    ]

    try:
        async with AsyncSessionLocal() as db:
            repo = Repository(
                url=f"https://github.com/cognicode-bench/hybrid-{suffix}",
                owner="cognicode-bench",
                name=f"hybrid-{suffix}",
                default_branch="main",
            )
            db.add(repo)
            await db.flush()
            repo_id = repo.id

            version = RepositoryVersion(
                repository_id=repo.id,
                commit_sha=f"bench-{suffix}",
                status=VersionStatus.COMPLETED,
                progress_pct=100,
            )
            db.add(version)
            await db.flush()
            repo.active_version_id = version.id

            for path, sym, content, vec in docs:
                f = IndexedFile(
                    version_id=version.id,
                    file_path=path,
                    language="python",
                    sha256=hashlib.sha256(content.encode()).hexdigest(),
                    size_bytes=len(content),
                    line_count=len(content.splitlines()),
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
                    symbol_name=sym,
                    chunk_type="function",
                    start_line=1,
                    end_line=len(content.splitlines()),
                    content=content,
                    content_hash=compute_chunk_content_hash(path, sym, content),
                    token_count=len(content.split()),
                )
                db.add(ch)
                await db.flush()
                db.add(
                    Embedding(
                        chunk_id=ch.id,
                        version_id=version.id,
                        model_name="controlled-basis-1536",
                        embedding=vec,
                    )
                )
            await db.commit()

            summary: dict[str, dict[str, float]] = {}
            for mode in ("bm25", "vector", "hybrid_rrf"):
                r5s: list[float] = []
                r10s: list[float] = []
                rrs: list[float] = []
                lats: list[float] = []
                for query_text, expected_file, q_vec in queries:
                    t0 = time.perf_counter()
                    if mode == "bm25":
                        hits = await search_bm25(repo.id, version.id, query_text, db, top_k=10)
                    elif mode == "vector":
                        hits = await search_vector_by_embedding(
                            repo.id, version.id, q_vec, db, top_k=10
                        )
                    else:
                        b_hits = await search_bm25(repo.id, version.id, query_text, db, top_k=10)
                        v_hits = await search_vector_by_embedding(
                            repo.id, version.id, q_vec, db, top_k=10
                        )
                        hits = fuse_reciprocal_rank(b_hits, v_hits, top_k=10, rrf_k=60)
                    lats.append((time.perf_counter() - t0) * 1000.0)
                    files = [h.file_path for h in hits]
                    r5s.append(compute_recall_at_k(files, [expected_file], k=5))
                    r10s.append(compute_recall_at_k(files, [expected_file], k=10))
                    rrs.append(compute_reciprocal_rank(files, [expected_file]))

                summary[mode] = {
                    "recall_at_5": round(sum(r5s) / len(r5s), 4),
                    "recall_at_10": round(sum(r10s) / len(r10s), 4),
                    "mrr": round(sum(rrs) / len(rrs), 4),
                    "avg_latency_ms": round(sum(lats) / len(lats), 2),
                }

        return {
            "status": "MEASURED",
            "kind": "CONTROLLED_FIXTURE",
            "corpus_files": len(docs),
            "queries_count": len(queries),
            "note": "Uses synthetic 1536-dim basis vectors to isolate pgvector+RRF behavior independently of external embedding APIs.",
            "modes": summary,
        }
    finally:
        if repo_id is not None:
            async with AsyncSessionLocal() as db:
                row = await db.scalar(select(Repository).where(Repository.id == repo_id))
                if row is not None:
                    await db.delete(row)
                    await db.commit()


async def evaluate_citation_and_abstention(db: AsyncSession) -> dict[str, Any]:
    """Evaluate deterministic verifier precision/rejection and live Gemini grounding + abstention."""
    suffix = uuid.uuid4().hex[:8]
    ephemeral_repo_id: uuid.UUID | None = None

    auth_code = (
        "def authenticate_user(username: str, password: str) -> bool:\n"
        "    # Verify salted hash credentials against database\n"
        "    return verify_password_hash(username, password)\n"
    )
    readme_code = "# CogniCode\nRun pytest to execute tests.\n"

    try:
        async with AsyncSessionLocal() as iso_db:
            repo = Repository(
                url=f"https://github.com/cognicode-bench/cite-{suffix}",
                owner="cognicode-bench",
                name=f"cite-{suffix}",
                default_branch="main",
            )
            iso_db.add(repo)
            await iso_db.flush()
            ephemeral_repo_id = repo.id
            ver = RepositoryVersion(
                repository_id=repo.id,
                commit_sha=f"cite-{suffix}",
                status=VersionStatus.COMPLETED,
                progress_pct=100,
            )
            iso_db.add(ver)
            await iso_db.flush()
            iso_db.add_all(
                [
                    IndexedFile(
                        version_id=ver.id,
                        file_path="app/auth.py",
                        language="python",
                        sha256=hashlib.sha256(auth_code.encode()).hexdigest(),
                        size_bytes=len(auth_code),
                        line_count=3,
                        content=auth_code,
                        is_important=True,
                    ),
                    IndexedFile(
                        version_id=ver.id,
                        file_path="README.md",
                        language="markdown",
                        sha256=hashlib.sha256(readme_code.encode()).hexdigest(),
                        size_bytes=len(readme_code),
                        line_count=2,
                        content=readme_code,
                        is_important=True,
                    ),
                ]
            )
            await iso_db.commit()

            retrieved = [
                RetrievedChunk(
                    chunk_id=uuid.uuid4(),
                    repository_id=repo.id,
                    version_id=ver.id,
                    file_path="app/auth.py",
                    language="python",
                    symbol_name="authenticate_user",
                    chunk_type="function",
                    start_line=1,
                    end_line=3,
                    content=auth_code,
                    score=1.0,
                    retrieval_method="bm25",
                ),
                RetrievedChunk(
                    chunk_id=uuid.uuid4(),
                    repository_id=repo.id,
                    version_id=ver.id,
                    file_path="README.md",
                    language="markdown",
                    symbol_name=None,
                    chunk_type="markdown",
                    start_line=1,
                    end_line=2,
                    content=readme_code,
                    score=0.5,
                    retrieval_method="bm25",
                ),
            ]

            valid_resp = StructuredRAGResponse(
                answer_markdown="Password verification happens in `authenticate_user`.",
                abstained=False,
                claims=[
                    ProposedClaim(
                        statement="authenticate_user calls verify_password_hash on credentials.",
                        claim_type="VERIFIED_FACT",
                        citations=[
                            ProposedCitation(
                                file_path="app/auth.py",
                                start_line=1,
                                end_line=3,
                                quoted_snippet="return verify_password_hash(username, password)",
                                explanation="Verifies password hash.",
                            )
                        ],
                    )
                ],
            )
            bad_resp = StructuredRAGResponse(
                answer_markdown="Stripe payments handle checkout.",
                abstained=False,
                claims=[
                    ProposedClaim(
                        statement="StripeClient charges credit cards.",
                        claim_type="VERIFIED_FACT",
                        citations=[
                            ProposedCitation(
                                file_path="app/nonexistent.py",
                                start_line=1,
                                end_line=4,
                                quoted_snippet="stripe.charge()",
                                explanation="Missing file",
                            ),
                            ProposedCitation(
                                file_path="app/auth.py",
                                start_line=1,
                                end_line=99,
                                quoted_snippet="verify_password_hash",
                                explanation="Invalid line range",
                            ),
                            ProposedCitation(
                                file_path="README.md",
                                start_line=1,
                                end_line=2,
                                quoted_snippet="Run pytest to execute tests.",
                                explanation="Unrelated claim snippet",
                            ),
                        ],
                    )
                ],
            )
            abst_missing_resp = StructuredRAGResponse(
                answer_markdown="Insufficient evidence in the indexed repository to describe Kubernetes Helm charts.",
                abstained=True,
                abstention_reason="No Kubernetes or Helm configuration files were retrieved.",
                claims=[],
            )
            unabstained_missing_resp = StructuredRAGResponse(
                answer_markdown="Helm chart deploys 3 Redis shards.",
                abstained=False,
                claims=[
                    ProposedClaim(
                        statement="Helm configures 3 Redis shards.",
                        claim_type="VERIFIED_FACT",
                        citations=[],
                    )
                ],
            )

            v_ok = await verify_rag_response(ver.id, valid_resp, retrieved, iso_db)
            v_bad = await verify_rag_response(ver.id, bad_resp, retrieved, iso_db)
            v_abst = await verify_rag_response(ver.id, abst_missing_resp, [], iso_db)
            v_unabst = await verify_rag_response(ver.id, unabstained_missing_resp, [], iso_db)

            det_metrics = {
                "valid_citation_accepted": len(v_ok.verified_citations) == 1 and v_ok.evidence_status == EvidenceStatus.VERIFIED,
                "invalid_citations_rejected": len(v_bad.rejected_citations),
                "invalid_citations_total": 3,
                "citation_rejection_rate": round(len(v_bad.rejected_citations) / 3.0, 4),
                "abstention_verified_when_empty": v_abst.evidence_status == EvidenceStatus.INSUFFICIENT_EVIDENCE,
                "ungrounded_claim_blocked": v_unabst.evidence_status == EvidenceStatus.INSUFFICIENT_EVIDENCE,
                "verifier_cases_passed": sum(
                    [
                        v_ok.evidence_status == EvidenceStatus.VERIFIED,
                        len(v_bad.rejected_citations) == 3 and v_bad.evidence_status == EvidenceStatus.INSUFFICIENT_EVIDENCE,
                        v_abst.evidence_status == EvidenceStatus.INSUFFICIENT_EVIDENCE,
                        v_unabst.evidence_status == EvidenceStatus.INSUFFICIENT_EVIDENCE,
                    ]
                ),
                "verifier_cases_total": 4,
            }
    finally:
        if ephemeral_repo_id is not None:
            async with AsyncSessionLocal() as cleanup_db:
                row = await cleanup_db.scalar(
                    select(Repository).where(Repository.id == ephemeral_repo_id)
                )
                if row is not None:
                    await cleanup_db.delete(row)
                    await cleanup_db.commit()

    # Live Gemini RAG + Abstention probes on spring-petclinic
    cfg = get_settings()
    provider = get_llm_provider(cfg)
    petclinic = await _find_petclinic_repo(db)
    live_rag: dict[str, Any] = {"status": "UNAVAILABLE"}

    if petclinic is not None and provider.is_configured:
        repo, version = petclinic
        probes = [
            {
                "question": "How does OwnerController handle finding owners by last name?",
                "expect_abstain": False,
            },
            {
                "question": "What fields are defined on the Owner entity in Spring Petclinic?",
                "expect_abstain": False,
            },
            {
                "question": "How does CogniCode process Stripe subscription billing webhooks using Kubernetes Helm charts?",
                "expect_abstain": True,
            },
            {
                "question": "Where is GraphQL federation implemented for RabbitMQ payment sagas in this repository?",
                "expect_abstain": True,
            },
        ]
        probe_results: list[dict[str, Any]] = []
        conv_id: uuid.UUID | None = None
        try:
            conv = Conversation(
                repository_id=repo.id,
                version_id=version.id,
                title="Phase 8 Automated Evaluation Probe",
            )
            db.add(conv)
            await db.commit()
            await db.refresh(conv)
            conv_id = conv.id

            for probe in probes:
                try:
                    outcome = await answer_repository_question(
                        repository=repo,
                        conversation=conv,
                        question=probe["question"],
                        db=db,
                        top_k=8,
                        settings=cfg,
                    )
                    total_cites = len(outcome.verification.verified_citations) + len(
                        outcome.verification.rejected_citations
                    )
                    valid_rate = (
                        len(outcome.verification.verified_citations) / total_cites
                        if total_cites > 0
                        else 0.0
                    )
                    did_abstain = (
                        outcome.verification.evidence_status == EvidenceStatus.INSUFFICIENT_EVIDENCE
                    )
                    probe_results.append(
                        {
                            "question": probe["question"],
                            "expect_abstain": probe["expect_abstain"],
                            "actual_status": outcome.verification.evidence_status.value,
                            "verified_citations": len(outcome.verification.verified_citations),
                            "rejected_citations": len(outcome.verification.rejected_citations),
                            "citation_validity_rate": round(valid_rate, 4),
                            "abstention_correct": (
                                did_abstain if probe["expect_abstain"] else not did_abstain
                            ),
                            "latency_ms": round(outcome.latency_ms, 2),
                        }
                    )
                except Exception as exc:
                    probe_results.append(
                        {
                            "question": probe["question"],
                            "expect_abstain": probe["expect_abstain"],
                            "error": str(exc)[:300],
                        }
                    )

            completed = [p for p in probe_results if "error" not in p]
            answerable = [p for p in completed if not p["expect_abstain"]]
            total_verified_cites = sum(p["verified_citations"] for p in answerable)
            total_proposed_cites = sum(
                p["verified_citations"] + p["rejected_citations"] for p in answerable
            )
            live_rag = {
                "status": "MEASURED" if completed else "ERROR",
                "provider": cfg.openai_chat_model,
                "probes_completed": len(completed),
                "probes_total": len(probes),
                "answerable_citation_validity_rate": (
                    round(total_verified_cites / total_proposed_cites, 4)
                    if total_proposed_cites > 0
                    else 0.0
                ),
                "abstention_accuracy": (
                    round(
                        sum(1 for p in completed if p["abstention_correct"]) / len(completed),
                        4,
                    )
                    if completed
                    else 0.0
                ),
                "avg_rag_latency_ms": (
                    round(sum(p["latency_ms"] for p in completed) / len(completed), 2)
                    if completed
                    else 0.0
                ),
                "probes": probe_results,
            }
        finally:
            if conv_id is not None:
                row = await db.scalar(select(Conversation).where(Conversation.id == conv_id))
                if row is not None:
                    await db.delete(row)
                    await db.commit()

    return {
        "deterministic_verifier": det_metrics,
        "live_rag": live_rag,
    }


async def evaluate_architecture_and_impact(db: AsyncSession) -> dict[str, Any]:
    """Measure live Spring Petclinic architecture graph & reverse-dependency impact accuracy and latency."""
    found = await _find_petclinic_repo(db)
    if found is None:
        return {"status": "UNAVAILABLE", "reason": "spring-projects/spring-petclinic not indexed."}

    repo, version = found

    t0 = time.perf_counter()
    graph_main = await build_architecture_graph(
        repository_id=repo.id,
        version_id=version.id,
        commit_sha=version.commit_sha,
        db=db,
        include_tests=True,
        include_isolated=True,
        limit=250,
    )
    cold_graph_ms = (time.perf_counter() - t0) * 1000.0

    t1 = time.perf_counter()
    graph_warm = await build_architecture_graph(
        repository_id=repo.id,
        version_id=version.id,
        commit_sha=version.commit_sha,
        db=db,
        include_tests=False,
        include_isolated=False,
        limit=150,
    )
    warm_graph_ms = (time.perf_counter() - t1) * 1000.0

    node_by_label = {n.label: n for n in graph_main.nodes}
    node_by_id = {n.id: n for n in graph_main.nodes}
    edge_pairs = {
        (node_by_id[e.source].label, node_by_id[e.target].label)
        for e in graph_main.edges
        if e.source in node_by_id and e.target in node_by_id
    }

    expected_roles = {
        "OwnerController": "CONTROLLER",
        "VetController": "CONTROLLER",
        "VisitController": "CONTROLLER",
        "OwnerRepository": "REPOSITORY",
        "Owner": "ENTITY",
        "Pet": "ENTITY",
        "Visit": "ENTITY",
        "OwnerControllerTests": "TEST",
    }
    role_matches = sum(
        1
        for label, expected in expected_roles.items()
        if label in node_by_label and node_by_label[label].node_type == expected
    )

    expected_edges = [
        ("OwnerController", "OwnerRepository"),
        ("OwnerController", "Owner"),
        ("OwnerRepository", "Owner"),
        ("PetController", "Owner"),
        ("VisitController", "Owner"),
        ("Owner", "Pet"),
        ("Pet", "Visit"),
    ]
    edge_matches = sum(1 for pair in expected_edges if pair in edge_pairs)

    owner_file = "src/main/java/org/springframework/samples/petclinic/owner/Owner.java"
    t2 = time.perf_counter()
    impact_owner = await analyze_change_impact(
        repository_id=repo.id,
        version_id=version.id,
        commit_sha=version.commit_sha,
        db=db,
        file_path=owner_file,
        max_depth=4,
    )
    impact_owner_ms = (time.perf_counter() - t2) * 1000.0

    owner_repo_file = "src/main/java/org/springframework/samples/petclinic/owner/OwnerRepository.java"
    t3 = time.perf_counter()
    impact_repo = await analyze_change_impact(
        repository_id=repo.id,
        version_id=version.id,
        commit_sha=version.commit_sha,
        db=db,
        file_path=owner_repo_file,
        max_depth=4,
    )
    impact_repo_ms = (time.perf_counter() - t3) * 1000.0

    owner_dependent_labels = set()
    owner_test_labels = set()
    if impact_owner is not None:
        owner_dependent_labels = {
            *(c.node.label for c in impact_owner.direct_dependents),
            *(c.node.label for c in impact_owner.indirect_impacts),
        }
        owner_test_labels = {c.node.label for c in impact_owner.related_tests}

    expected_owner_dependents = {"OwnerRepository", "OwnerController", "PetController", "VisitController"}
    owner_impact_hits = sum(1 for lbl in expected_owner_dependents if lbl in owner_dependent_labels)

    return {
        "status": "MEASURED",
        "kind": "LIVE_REPOSITORY",
        "repository": f"{repo.owner}/{repo.name}",
        "architecture_graph": {
            "full_nodes": len(graph_main.nodes),
            "full_edges": len(graph_main.edges),
            "default_filtered_nodes": len(graph_warm.nodes),
            "default_filtered_edges": len(graph_warm.edges),
            "modules_count": len(graph_main.modules),
            "node_type_counts": graph_main.node_type_counts,
            "cold_load_ms": round(cold_graph_ms, 2),
            "filtered_load_ms": round(warm_graph_ms, 2),
            "expected_role_accuracy": round(role_matches / len(expected_roles), 4),
            "expected_role_matches": f"{role_matches}/{len(expected_roles)}",
            "expected_edge_recall": round(edge_matches / len(expected_edges), 4),
            "expected_edge_matches": f"{edge_matches}/{len(expected_edges)}",
        },
        "impact_analysis": {
            "owner_target_found": impact_owner is not None,
            "owner_latency_ms": round(impact_owner_ms, 2),
            "owner_direct_dependents": len(impact_owner.direct_dependents) if impact_owner else 0,
            "owner_indirect_impacts": len(impact_owner.indirect_impacts) if impact_owner else 0,
            "owner_related_tests": len(impact_owner.related_tests) if impact_owner else 0,
            "owner_cycles_detected": impact_owner.cycles_detected if impact_owner else 0,
            "owner_expected_dependent_recall": round(
                owner_impact_hits / len(expected_owner_dependents), 4
            ),
            "owner_test_candidates_sample": sorted(owner_test_labels)[:6],
            "owner_repository_latency_ms": round(impact_repo_ms, 2),
            "owner_repository_direct_dependents": (
                len(impact_repo.direct_dependents) if impact_repo else 0
            ),
        },
    }


async def benchmark_ingestion_and_sync() -> dict[str, Any]:
    """Measure full ingestion vs incremental sync latency and file/chunk reuse on a controlled repo."""
    suffix = uuid.uuid4().hex[:8]
    repo_id: uuid.UUID | None = None

    with tempfile.TemporaryDirectory(prefix="cognicode-phase8-sync-") as tmp:
        tmp_path = Path(tmp)
        local_repo = tmp_path / "repo"
        storage_root = tmp_path / "storage"
        storage_root.mkdir(parents=True, exist_ok=True)
        cfg = Settings(openai_api_key="", repo_storage_dir=str(storage_root))

        files: dict[str, str] = {
            "src/pkg/core.py": "def base_rate():\n    return 0.05\n",
            "src/pkg/modified.py": "from pkg.core import base_rate\n\ndef compute_tax(x):\n    return x * base_rate()\n",
            "src/pkg/to_delete.py": "def deprecated_fn():\n    return True\n",
        }
        for i in range(1, 46):
            files[f"src/pkg/unchanged_{i}.py"] = (
                f"from pkg.core import base_rate\n\ndef worker_{i}(val):\n    return val + base_rate() + {i}\n"
            )

        c1_sha = _init_git_repo(local_repo, files, "Initial 48-file corpus")

        try:
            async with AsyncSessionLocal() as db:
                repo = Repository(
                    url=f"https://github.com/cognicode-bench/sync-{suffix}",
                    owner="cognicode-bench",
                    name=f"sync-{suffix}",
                    default_branch="main",
                )
                db.add(repo)
                await db.flush()
                repo_id = repo.id
                v1 = RepositoryVersion(
                    repository_id=repo.id,
                    commit_sha=f"queued-{suffix}",
                    status=VersionStatus.QUEUED,
                    progress_pct=0,
                )
                db.add(v1)
                await db.commit()
                v1_id = v1.id

            t_full_0 = time.perf_counter()
            await run_ingestion_job(
                repository_id=repo_id,
                version_id=v1_id,
                settings=cfg,
                clone_url_override=str(local_repo),
            )
            full_ingest_ms = (time.perf_counter() - t_full_0) * 1000.0

            # Prepare commit C2: 1 deleted, 1 added, 1 modified, 10 unchanged
            (local_repo / "src/pkg/to_delete.py").unlink()
            (local_repo / "src/pkg/added.py").write_text(
                "def added_helper(n):\n    return n * 2\n", encoding="utf-8"
            )
            (local_repo / "src/pkg/modified.py").write_text(
                "from pkg.core import base_rate\n\ndef compute_tax(x):\n    return round(x * base_rate(), 2)\n",
                encoding="utf-8",
            )
            _run_git(local_repo, "add", "-A")
            _run_git(local_repo, "commit", "-m", "Delta commit C2")
            c2_sha = _run_git(local_repo, "rev-parse", "HEAD")

            async with AsyncSessionLocal() as db:
                sync_ev = RepositorySyncEvent(
                    repository_id=repo_id,
                    trigger_type=SyncTriggerType.MANUAL,
                    from_commit_sha=c1_sha,
                    to_commit_sha=c2_sha,
                    status=SyncStatus.PENDING,
                )
                db.add(sync_ev)
                await db.commit()
                sync_ev_id = sync_ev.id

            t_sync_0 = time.perf_counter()
            await sync_service.run_incremental_sync_job(
                repository_id=repo_id,
                sync_event_id=sync_ev_id,
                settings=cfg,
                clone_url_override=str(local_repo),
            )
            incremental_sync_ms = (time.perf_counter() - t_sync_0) * 1000.0

            async with AsyncSessionLocal() as db:
                ev = await db.scalar(
                    select(RepositorySyncEvent).where(RepositorySyncEvent.id == sync_ev_id)
                )
                repo_row = await db.scalar(select(Repository).where(Repository.id == repo_id))
                assert ev is not None and repo_row is not None and repo_row.active_version_id is not None
                active_files = list(
                    (
                        await db.scalars(
                            select(IndexedFile).where(
                                IndexedFile.version_id == repo_row.active_version_id
                            )
                        )
                    ).all()
                )
                paths = {f.file_path for f in active_files}
                stale_deleted_present = "src/pkg/to_delete.py" in paths

            speedup = round(full_ingest_ms / incremental_sync_ms, 2) if incremental_sync_ms > 0 else 0.0
            files_reused = ev.stats_json.get("files_reused", 0) if ev.stats_json else 0
            files_reprocessed = ev.stats_json.get("files_reprocessed", 0) if ev.stats_json else 0
            total_c2_files = files_reused + files_reprocessed
            return {
                "status": "MEASURED",
                "kind": "CONTROLLED_LOCAL_GIT",
                "corpus_files": len(files),
                "full_ingestion_ms": round(full_ingest_ms, 2),
                "incremental_sync_ms": round(incremental_sync_ms, 2),
                "sync_vs_full_speedup_x": speedup,
                "files_reused": files_reused,
                "files_reprocessed": files_reprocessed,
                "parsed_files_avoided_pct": (
                    round((files_reused / total_c2_files) * 100.0, 1) if total_c2_files else 0.0
                ),
                "added_files": ev.added_files,
                "modified_files": ev.modified_files,
                "deleted_files": ev.deleted_files,
                "stale_deleted_file_removed": not stale_deleted_present,
            }
        finally:
            if repo_id is not None:
                async with AsyncSessionLocal() as db:
                    row = await db.scalar(select(Repository).where(Repository.id == repo_id))
                    if row is not None:
                        await db.delete(row)
                        await db.commit()


async def benchmark_api_concurrency(db: AsyncSession) -> dict[str, Any]:
    """Measure DB health check latency and 10-way concurrent API request timings."""
    t_db0 = time.perf_counter()
    health = await check_database_health()
    db_health_ms = (time.perf_counter() - t_db0) * 1000.0

    found = await _find_petclinic_repo(db)
    if found is None:
        return {
            "status": "PARTIAL",
            "db_health_ms": round(db_health_ms, 2),
            "pgvector_enabled": health.pgvector_enabled,
        }

    repo, _ = found
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        async def _timed_get(url: str) -> tuple[int, float]:
            t0 = time.perf_counter()
            resp = await client.get(url)
            return resp.status_code, (time.perf_counter() - t0) * 1000.0

        async def _timed_search() -> tuple[int, float]:
            t0 = time.perf_counter()
            resp = await client.post(
                f"/api/v1/repositories/{repo.id}/search/bm25",
                json={"query": "OwnerController findOwner", "top_k": 5, "allow_bm25_fallback": True},
            )
            return resp.status_code, (time.perf_counter() - t0) * 1000.0

        tasks = [
            _timed_get("/api/v1/health"),
            _timed_get("/api/v1/health"),
            _timed_get(f"/api/v1/repositories/{repo.id}/architecture?limit=150"),
            _timed_get(f"/api/v1/repositories/{repo.id}/architecture?limit=150"),
            _timed_get(f"/api/v1/repositories/{repo.id}/search?q=Owner"),
            _timed_get(f"/api/v1/repositories/{repo.id}/search?q=Visit"),
            _timed_search(),
            _timed_search(),
            _timed_search(),
            _timed_search(),
        ]
        t_batch_0 = time.perf_counter()
        outcomes = await asyncio.gather(*tasks)
        batch_wall_ms = (time.perf_counter() - t_batch_0) * 1000.0

    statuses = [s for s, _ in outcomes]
    latencies = [ms for _, ms in outcomes]
    return {
        "status": "MEASURED",
        "db_health_ms": round(db_health_ms, 2),
        "pgvector_enabled": health.pgvector_enabled,
        "concurrent_requests": len(outcomes),
        "all_http_200": all(code == 200 for code in statuses),
        "batch_wall_time_ms": round(batch_wall_ms, 2),
        "p50_latency_ms": _percentile(latencies, 50),
        "p95_latency_ms": _percentile(latencies, 95),
        "max_latency_ms": round(max(latencies), 2) if latencies else 0.0,
    }


async def run_phase8_evaluation_suite(questions_path: Path) -> dict[str, Any]:
    """Execute the full Phase 8 evaluation and performance benchmark suite."""
    async with AsyncSessionLocal() as db:
        live_retrieval = await evaluate_live_petclinic_retrieval(db, questions_path)
        citation_and_abstention = await evaluate_citation_and_abstention(db)
        architecture_and_impact = await evaluate_architecture_and_impact(db)
        concurrency = await benchmark_api_concurrency(db)

    controlled_hybrid = await evaluate_controlled_hybrid_retrieval()
    ingestion_and_sync = await benchmark_ingestion_and_sync()

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "live_petclinic_retrieval": live_retrieval,
        "controlled_hybrid_comparison": controlled_hybrid,
        "citation_verification_and_abstention": citation_and_abstention,
        "architecture_and_impact_analysis": architecture_and_impact,
        "ingestion_and_incremental_sync": ingestion_and_sync,
        "api_concurrency_and_db_health": concurrency,
    }
