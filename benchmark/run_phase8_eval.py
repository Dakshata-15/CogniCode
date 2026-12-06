"""Run the complete CogniCode Phase 8 reproducible evaluation & performance benchmark suite."""

import asyncio
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.evaluation.phase8_suite import run_phase8_evaluation_suite


async def main() -> None:
    questions_path = ROOT / "benchmark" / "questions.json"
    report = await run_phase8_evaluation_suite(questions_path)

    out_path = ROOT / "benchmark" / "results" / "phase8-evaluation.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(json.dumps(report, indent=2))
    print(f"\nSaved Phase 8 report to: {out_path.relative_to(ROOT)}")


if __name__ == "__main__":
    asyncio.run(main())
