"""CLI runner for CogniCode retrieval benchmark evaluation."""

import argparse
import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import select  # noqa: E402

from app.api.explorer import _get_active_version  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.database.session import AsyncSessionLocal  # noqa: E402
from app.evaluation.runner import run_retrieval_benchmark, seed_questions_from_file  # noqa: E402
from app.models.benchmark import BenchmarkQuestion  # noqa: E402
from app.models.enums import RetrievalMode  # noqa: E402
from app.models.repository import Repository  # noqa: E402


async def main() -> None:
    parser = argparse.ArgumentParser(description="Run CogniCode retrieval benchmark.")
    parser.add_argument("--repo-slug", default="spring-projects/spring-petclinic")
    parser.add_argument("--run-name", default=f"eval-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}")
    parser.add_argument("--top-k", type=int, default=5)
    args = parser.parse_args()

    owner, name = args.repo_slug.split("/", 1)
    async with AsyncSessionLocal() as db:
        await seed_questions_from_file(db)
        repo = await db.scalar(
            select(Repository).where(Repository.owner == owner, Repository.name == name)
        )
        if repo is None:
            raise SystemExit(f"Repository '{args.repo_slug}' is not ingested yet.")

        version = await _get_active_version(repo.id, db)
        questions = list(
            (
                await db.scalars(
                    select(BenchmarkQuestion).where(BenchmarkQuestion.repo_slug == args.repo_slug)
                )
            ).all()
        )
        outcome = await run_retrieval_benchmark(
            repository=repo,
            version=version,
            questions=questions,
            modes=[RetrievalMode.BM25, RetrievalMode.VECTOR, RetrievalMode.HYBRID_RRF],
            run_name=args.run_name,
            db=db,
            top_k=args.top_k,
            settings=get_settings(),
        )

    summary = {
        "repository": args.repo_slug,
        "commit_sha": version.commit_sha,
        "questions_evaluated": outcome.questions_evaluated,
        "results": [
            {
                "mode": r.retrieval_mode.value,
                "recall_at_5": r.recall_at_5,
                "recall_at_10": r.config_json.get("recall_at_10"),
                "mrr": r.mrr,
                "retrieval_latency_ms": r.retrieval_latency_ms,
                "embedding_provider": r.config_json.get("embedding_provider"),
                "embedding_model": r.config_json.get("embedding_model"),
            }
            for r in outcome.results
        ],
        "skipped_modes": [
            {"mode": s.mode.value, "reason": s.reason} for s in outcome.skipped_modes
        ],
    }
    results_dir = Path(__file__).resolve().parent / "results"
    results_dir.mkdir(parents=True, exist_ok=True)
    out_file = results_dir / f"{args.run_name}.json"
    out_file.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
