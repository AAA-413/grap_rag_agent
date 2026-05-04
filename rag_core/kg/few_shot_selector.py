"""Auto-select the 2 hardest document cases for few-shot examples.

Strategy: rank documents by (unique entity types × unique relation types),
pick the top 2, and generate step-by-step few-shot examples from rule-extracted
gold-standard results.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Set

from rag_core.kg.schema import NODE_LABELS, RELATIONSHIP_TYPES

ROOT = Path(__file__).resolve().parents[2]
GRAPH_OUTPUT = ROOT / "graph_output"


@dataclass
class DocComplexity:
    filename: str
    entity_types: Set[str] = field(default_factory=set)
    relation_types: Set[str] = field(default_factory=set)
    node_count: int = 0
    relation_count: int = 0

    @property
    def score(self) -> int:
        return len(self.entity_types) * len(self.relation_types)


def _source_files(filename: str, raw: str) -> bool:
    """Check if filename appears in semicolon-separated source_files field."""
    return filename in (s.strip() for s in raw.split(";"))


def rank_documents(nodes_path: Path | None = None, rels_path: Path | None = None) -> List[DocComplexity]:
    """Rank documents by complexity: (#entity_types × #relation_types)."""
    nodes_path = nodes_path or (GRAPH_OUTPUT / "nodes.csv")
    rels_path = rels_path or (GRAPH_OUTPUT / "relationships.csv")

    # Collect all doc filenames
    doc_names: Set[str] = set()
    with open(nodes_path, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            for fn in row.get("source_files", "").split(";"):
                fn = fn.strip()
                if fn:
                    doc_names.add(fn)

    complexities: Dict[str, DocComplexity] = {fn: DocComplexity(filename=fn) for fn in doc_names}

    # Count entities per doc
    with open(nodes_path, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            label = row.get("label", "")
            sf = row.get("source_files", "")
            for fn in doc_names:
                if _source_files(fn, sf):
                    c = complexities[fn]
                    c.entity_types.add(label)
                    c.node_count += 1

    # Count relationships per doc
    with open(rels_path, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            rtype = row.get("type", "")
            sf = row.get("source_file", "")
            for fn in doc_names:
                if fn in sf:
                    c = complexities[fn]
                    c.relation_types.add(rtype)
                    c.relation_count += 1

    ranked = sorted(complexities.values(), key=lambda c: c.score, reverse=True)
    return ranked


def pick_top_k(k: int = 2) -> List[DocComplexity]:
    """Pick the top-K hardest docs for few-shot examples."""
    ranked = rank_documents()
    return ranked[:k]
