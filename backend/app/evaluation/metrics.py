"""Deterministic retrieval evaluation metrics (Recall@K and Mean Reciprocal Rank)."""

from collections.abc import Sequence


def deduplicated_file_ranking(file_paths: Sequence[str]) -> list[str]:
    """Preserve first-seen ranking order of unique file paths across retrieved chunks."""
    seen: set[str] = set()
    ordered: list[str] = []
    for path in file_paths:
        if path not in seen:
            seen.add(path)
            ordered.append(path)
    return ordered


def compute_recall_at_k(
    retrieved_files: Sequence[str],
    ground_truth_files: Sequence[str],
    k: int = 5,
) -> float:
    """Compute Recall@K over unique retrieved file paths."""
    if not ground_truth_files:
        return 1.0
    unique_top_k = set(deduplicated_file_ranking(retrieved_files)[:k])
    relevant = set(ground_truth_files)
    hits = len(unique_top_k & relevant)
    return hits / len(relevant)


def compute_reciprocal_rank(
    retrieved_files: Sequence[str],
    ground_truth_files: Sequence[str],
) -> float:
    """Compute Reciprocal Rank (1/rank of first ground-truth file hit, else 0.0)."""
    if not ground_truth_files:
        return 1.0
    relevant = set(ground_truth_files)
    for rank, path in enumerate(deduplicated_file_ranking(retrieved_files), start=1):
        if path in relevant:
            return 1.0 / rank
    return 0.0
