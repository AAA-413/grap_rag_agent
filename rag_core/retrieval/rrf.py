"""Reciprocal Rank Fusion (RRF) for merging multiple retrieval result lists.

RRF is score-free: it only uses rank positions, making it robust to different
score scales (e.g., cosine distance vs L2 distance, or graph vs vector results).
"""

from __future__ import annotations

from typing import Any, Dict, List


def rrf_merge(
    result_lists: List[List[Dict[str, Any]]],
    k: int = 60,
    top_n: int = 6,
    id_key: str = "chunk_id",
) -> List[Dict[str, Any]]:
    """Merge multiple ranked result lists using Reciprocal Rank Fusion.

    Args:
        result_lists: list of ranked result lists. Each result is a dict
            that must contain id_key for deduplication.
        k: RRF constant (default 60, standard in literature).
        top_n: number of results to return after fusion.
        id_key: key used to identify unique results for deduplication.

    Returns:
        merged list sorted by RRF score (descending), limited to top_n.
    """
    scores: Dict[str, float] = {}
    best_entry: Dict[str, Dict] = {}

    for result_list in result_lists:
        for rank, entry in enumerate(result_list):
            rid = entry.get(id_key, "")
            if not rid:
                continue
            # RRF score: 1 / (k + rank + 1)
            scores[rid] = scores.get(rid, 0.0) + 1.0 / (k + rank + 1)
            # Keep the entry with the best (lowest) distance for each chunk
            if rid not in best_entry or entry.get("distance", 999) < best_entry[rid].get("distance", 999):
                best_entry[rid] = entry

    # Sort by RRF score descending
    ranked_ids = sorted(scores.keys(), key=lambda rid: scores[rid], reverse=True)

    result = []
    for rid in ranked_ids[:top_n]:
        entry = dict(best_entry[rid])
        entry["rrf_score"] = round(scores[rid], 6)
        result.append(entry)

    return result
