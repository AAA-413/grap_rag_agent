"""Retrieval quality metrics for vector search evaluation.

Metrics:
  - recall_at_k: fraction of relevant chunks found in top-K
  - precision_at_k: fraction of top-K chunks that are relevant
  - mrr: Mean Reciprocal Rank of first relevant result
  - hit_rate_by_source: per-document recall breakdown
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List, Set, Tuple

GT_PATH = Path(__file__).resolve().parents[2] / "eval" / "retrieval_ground_truth.json"


def load_ground_truth(path: Path | None = None) -> Dict:
    """Load retrieval ground truth dataset."""
    path = path or GT_PATH
    if not path.exists():
        raise FileNotFoundError(f"Ground truth not found: {path}")
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _extract_relevant_ids(gt_entry: Dict, min_relevance: str = "partially_relevant") -> Set[str]:
    """Extract relevant chunk IDs from a ground truth entry.

    Args:
        gt_entry: single question entry from ground truth JSON.
        min_relevance: "relevant" (strict) or "partially_relevant" (inclusive).
    """
    ids = set()
    for chunk in gt_entry.get("relevant_chunks", []):
        rel = chunk.get("relevance", "")
        if min_relevance == "relevant":
            if rel == "relevant":
                ids.add(chunk["chunk_id"])
        else:  # partially_relevant or better
            if rel in ("relevant", "partially_relevant"):
                ids.add(chunk["chunk_id"])
    return ids


def recall_at_k(retrieved_ids: List[str], relevant_ids: Set[str], k: int = 6) -> float:
    """Recall@K: fraction of relevant chunks found in top-K results.

    Args:
        retrieved_ids: ordered list of retrieved chunk IDs (rank 1 first).
        relevant_ids: set of ground-truth relevant chunk IDs.
        k: cutoff rank.

    Returns:
        recall value in [0, 1]. Returns 0 if relevant_ids is empty.
    """
    if not relevant_ids:
        return 0.0
    retrieved_top_k = set(retrieved_ids[:k])
    return len(retrieved_top_k & relevant_ids) / len(relevant_ids)


def precision_at_k(retrieved_ids: List[str], relevant_ids: Set[str], k: int = 6) -> float:
    """Precision@K: fraction of top-K results that are relevant.

    Args:
        retrieved_ids: ordered list of retrieved chunk IDs.
        relevant_ids: set of ground-truth relevant chunk IDs.
        k: cutoff rank.

    Returns:
        precision value in [0, 1].
    """
    if k == 0:
        return 0.0
    retrieved_top_k = retrieved_ids[:k]
    hits = sum(1 for cid in retrieved_top_k if cid in relevant_ids)
    return hits / k


def mrr(retrieved_ids: List[str], relevant_ids: Set[str]) -> float:
    """Mean Reciprocal Rank: 1/rank of the first relevant result.

    Returns:
        MRR value in [0, 1]. Returns 0 if no relevant result found.
    """
    for i, cid in enumerate(retrieved_ids):
        if cid in relevant_ids:
            return 1.0 / (i + 1)
    return 0.0


def ndcg_at_k(retrieved_ids: List[str], relevance_scores: Dict[str, float], k: int = 6) -> float:
    """Normalized Discounted Cumulative Gain@K.

    Args:
        retrieved_ids: ordered list of retrieved chunk IDs.
        relevance_scores: {chunk_id: relevance_grade} where grade is 0, 1, or 2.
            0 = irrelevant, 1 = partially_relevant, 2 = relevant.
        k: cutoff rank.

    Returns:
        nDCG value in [0, 1].
    """
    import math

    def dcg(scores: List[float]) -> float:
        return sum(s / math.log2(i + 2) for i, s in enumerate(scores))

    actual_scores = [relevance_scores.get(cid, 0) for cid in retrieved_ids[:k]]
    actual_dcg = dcg(actual_scores)

    ideal_scores = sorted(relevance_scores.values(), reverse=True)[:k]
    ideal_dcg = dcg(ideal_scores)

    return actual_dcg / ideal_dcg if ideal_dcg > 0 else 0.0


def hit_rate_by_source(
    retrieved_ids: List[str], ground_truth: Dict, k: int = 6
) -> Dict[str, Dict]:
    """Per-source-document recall breakdown.

    Returns:
        {source_file: {"relevant": N, "retrieved": N, "recall": float}}
    """
    # Build source_file -> relevant chunk IDs mapping
    source_relevant: Dict[str, Set[str]] = {}
    for qid, entry in ground_truth.items():
        for chunk in entry.get("relevant_chunks", []):
            cid = chunk["chunk_id"]
            # Extract source file from chunk_id (everything before -NNNN)
            parts = cid.rsplit("-", 1)
            if len(parts) == 2:
                source = parts[0]
                if source not in source_relevant:
                    source_relevant[source] = set()
                source_relevant[source].add(cid)

    retrieved_set = set(retrieved_ids[:k])
    result = {}
    for source, relevant_ids in source_relevant.items():
        hit = len(retrieved_set & relevant_ids)
        result[source] = {
            "relevant": len(relevant_ids),
            "retrieved": hit,
            "recall": hit / len(relevant_ids) if relevant_ids else 0,
        }

    return result


def evaluate_retrieval(
    retrieved_ids: List[str],
    question_id: str,
    ground_truth: Dict,
    k: int = 6,
    min_relevance: str = "partially_relevant",
) -> Dict:
    """Evaluate retrieval quality for a single question.

    Args:
        retrieved_ids: ordered list of retrieved chunk IDs.
        question_id: question ID in ground truth (e.g., "q1").
        ground_truth: full ground truth dict.
        k: cutoff for recall/precision.
        min_relevance: "relevant" or "partially_relevant".

    Returns:
        dict with recall, precision, mrr, and per-source breakdown.
    """
    entry = ground_truth.get(question_id)
    if not entry:
        return {"error": f"Question {question_id} not found in ground truth"}

    relevant_ids = _extract_relevant_ids(entry, min_relevance)

    # Build relevance scores for nDCG
    relevance_scores: Dict[str, float] = {}
    for chunk in entry.get("relevant_chunks", []):
        rel = chunk.get("relevance", "")
        if rel == "relevant":
            relevance_scores[chunk["chunk_id"]] = 2.0
        elif rel == "partially_relevant":
            relevance_scores[chunk["chunk_id"]] = 1.0

    return {
        "question_id": question_id,
        "question": entry.get("question", ""),
        "category": entry.get("category", ""),
        "k": k,
        "total_relevant": len(relevant_ids),
        "retrieved_in_top_k": len(set(retrieved_ids[:k]) & relevant_ids),
        "recall": round(recall_at_k(retrieved_ids, relevant_ids, k), 4),
        "precision": round(precision_at_k(retrieved_ids, relevant_ids, k), 4),
        "mrr": round(mrr(retrieved_ids, relevant_ids), 4),
        "ndcg": round(ndcg_at_k(retrieved_ids, relevance_scores, k), 4),
    }


def evaluate_retrieval_batch(
    results: Dict[str, List[str]],
    ground_truth: Dict,
    k: int = 6,
    min_relevance: str = "partially_relevant",
) -> Dict:
    """Evaluate retrieval quality across all questions.

    Args:
        results: {question_id: [retrieved_chunk_ids]}.
        ground_truth: full ground truth dict.
        k: cutoff.
        min_relevance: "relevant" or "partially_relevant".

    Returns:
        aggregate report with per-question and per-category breakdowns.
    """
    per_question = {}
    for qid in sorted(ground_truth.keys()):
        retrieved = results.get(qid, [])
        per_question[qid] = evaluate_retrieval(retrieved, qid, ground_truth, k, min_relevance)

    # Aggregate by category
    categories: Dict[str, List[Dict]] = {}
    for qid, qr in per_question.items():
        cat = qr.get("category", "unknown")
        categories.setdefault(cat, []).append(qr)

    category_summary = {}
    for cat, qrs in categories.items():
        n = len(qrs)
        category_summary[cat] = {
            "count": n,
            "avg_recall": round(sum(r["recall"] for r in qrs) / n, 4) if n else 0,
            "avg_precision": round(sum(r["precision"] for r in qrs) / n, 4) if n else 0,
            "avg_mrr": round(sum(r["mrr"] for r in qrs) / n, 4) if n else 0,
            "avg_ndcg": round(sum(r["ndcg"] for r in qrs) / n, 4) if n else 0,
        }

    all_recs = [r["recall"] for r in per_question.values()]
    all_prec = [r["precision"] for r in per_question.values()]
    all_mrr_vals = [r["mrr"] for r in per_question.values()]
    n = len(per_question)

    return {
        "k": k,
        "min_relevance": min_relevance,
        "total_questions": n,
        "overall": {
            "avg_recall": round(sum(all_recs) / n, 4) if n else 0,
            "avg_precision": round(sum(all_prec) / n, 4) if n else 0,
            "avg_mrr": round(sum(all_mrr_vals) / n, 4) if n else 0,
        },
        "by_category": category_summary,
        "per_question": per_question,
    }
