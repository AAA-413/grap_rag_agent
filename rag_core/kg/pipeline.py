"""Incremental extraction pipeline.

Tracks processed documents by content hash. On each run:
  1. Detect new/changed documents
  2. Extract entities + relationships (LLM, few-shot)
  3. Run entity resolution (rule + LLM)
  4. Merge with existing graph data
  5. Write combined output for Neo4j import

Supports two modes:
  --incremental (default): only process new/changed docs
  --full: reprocess all docs from scratch
"""

from __future__ import annotations

import csv
import hashlib
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from rag_core.client import LLMClient
from rag_core.config import AppConfig
from rag_core.kg.entity_resolver import (
    EntityResolver,
    apply_merge_map,
    apply_merge_map_to_relationships,
)
from rag_core.kg.extractor import (
    ExtractionResult,
    build_entity_few_shot,
    extract_one,
)
from rag_core.kg.few_shot_selector import pick_top_k
from rag_core.kg.schema import NODE_LABELS, RELATIONSHIP_TYPES

ROOT = Path(__file__).resolve().parents[2]
DOCS_DIR = ROOT / "enterprise_docs"
OUTPUT_DIR = ROOT / "llm_graph_output"
MANIFEST_PATH = OUTPUT_DIR / "extraction_manifest.json"


@dataclass
class DocManifest:
    """Tracks which documents have been processed and their content hashes."""

    filename: str
    content_hash: str
    extracted_at: str  # ISO timestamp
    entity_count: int
    relationship_count: int


@dataclass
class PipelineResult:
    """Result of a pipeline run."""

    mode: str  # "incremental" or "full"
    new_docs: List[str] = field(default_factory=list)
    skipped_docs: List[str] = field(default_factory=list)
    total_entities: int = 0
    total_relationships: int = 0
    merge_map: Dict[str, str] = field(default_factory=dict)
    elapsed_s: float = 0.0


def _file_hash(path: Path) -> str:
    """Compute SHA256 hash of file content."""
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def _load_manifest() -> Dict[str, DocManifest]:
    """Load the extraction manifest (filename -> DocManifest)."""
    if not MANIFEST_PATH.exists():
        return {}
    with open(MANIFEST_PATH, encoding="utf-8") as f:
        data = json.load(f)
    return {
        item["filename"]: DocManifest(**item)
        for item in data.get("docs", [])
    }


def _save_manifest(manifest: Dict[str, DocManifest]) -> None:
    """Save the extraction manifest."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    data = {
        "docs": [
            {
                "filename": m.filename,
                "content_hash": m.content_hash,
                "extracted_at": m.extracted_at,
                "entity_count": m.entity_count,
                "relationship_count": m.relationship_count,
            }
            for m in manifest.values()
        ]
    }
    with open(MANIFEST_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _load_existing_nodes() -> List[Dict[str, str]]:
    """Load existing nodes from llm_nodes.csv."""
    path = OUTPUT_DIR / "llm_nodes.csv"
    if not path.exists():
        return []
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _load_existing_relationships() -> List[Dict[str, str]]:
    """Load existing relationships from llm_relationships.csv."""
    path = OUTPUT_DIR / "llm_relationships.csv"
    if not path.exists():
        return []
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _merge_nodes(existing: List[Dict[str, str]], new: List[Dict[str, str]]) -> List[Dict[str, str]]:
    """Merge new nodes into existing, deduplicating by node_id."""
    by_id: Dict[str, Dict[str, str]] = {}
    for node in existing:
        by_id[node["node_id"]] = node
    for node in new:
        nid = node["node_id"]
        if nid in by_id:
            # Merge source_files
            old_files = set(by_id[nid].get("source_files", "").split(";"))
            new_files = set(node.get("source_files", "").split(";"))
            merged_files = sorted(old_files | new_files - {""})
            by_id[nid]["source_files"] = ";".join(merged_files)
            # Keep longer evidence
            if len(node.get("evidence", "")) > len(by_id[nid].get("evidence", "")):
                by_id[nid]["evidence"] = node["evidence"]
        else:
            by_id[nid] = node
    return list(by_id.values())


def _merge_relationships(existing: List[Dict[str, str]], new: List[Dict[str, str]]) -> List[Dict[str, str]]:
    """Merge new relationships into existing, deduplicating by (start_id, type, end_id)."""
    by_key: Dict[tuple, Dict[str, str]] = {}
    for rel in existing:
        key = (rel["start_id"], rel["type"], rel["end_id"])
        by_key[key] = rel
    for rel in new:
        key = (rel["start_id"], rel["type"], rel["end_id"])
        if key not in by_key:
            by_key[key] = rel
    return list(by_key.values())


def detect_changes(doc_dir: Path | None = None) -> tuple[List[Path], List[str]]:
    """Detect new or changed documents.

    Returns:
        (new_paths, skipped_filenames): docs to process, docs to skip.
    """
    doc_dir = doc_dir or DOCS_DIR
    manifest = _load_manifest()
    new_paths: List[Path] = []
    skipped: List[str] = []

    for path in sorted(doc_dir.glob("*.md")):
        current_hash = _file_hash(path)
        if path.name in manifest and manifest[path.name].content_hash == current_hash:
            skipped.append(path.name)
        else:
            new_paths.append(path)

    return new_paths, skipped


def run_incremental(
    client: LLMClient,
    resolver: EntityResolver | None = None,
    doc_dir: Path | None = None,
    output_dir: Path | None = None,
) -> PipelineResult:
    """Run incremental extraction: only process new/changed documents."""
    t0 = time.perf_counter()
    doc_dir = doc_dir or DOCS_DIR
    output_dir = output_dir or OUTPUT_DIR
    resolver = resolver or EntityResolver(client, use_llm=True)

    new_paths, skipped = detect_changes(doc_dir)
    if not new_paths:
        return PipelineResult(
            mode="incremental",
            skipped_docs=skipped,
            elapsed_s=time.perf_counter() - t0,
        )

    # Build few-shot from existing rule baseline (if available)
    few_shot_text = _build_few_shot(doc_dir)

    # Extract new documents
    new_results: List[ExtractionResult] = []
    for path in new_paths:
        print(f"  [incremental] Extracting: {path.name} ...")
        result = extract_one(client, path, few_shot_text)

        # Entity resolution
        doc_content = path.read_text(encoding="utf-8")
        result.entities, result.relationships, doc_merge_map = resolver.resolve_and_apply(
            result.entities, result.relationships, doc_content
        )
        new_results.append(result)
        print(f"    {len(result.entities)} entities, {len(result.relationships)} relationships, "
              f"{result.elapsed_s:.1f}s")

    # Convert to CSV rows
    new_nodes = _results_to_nodes(new_results)
    new_rels = _results_to_relationships(new_results)

    # Load and merge with existing
    existing_nodes = _load_existing_nodes()
    existing_rels = _load_existing_relationships()
    merged_nodes = _merge_nodes(existing_nodes, new_nodes)
    merged_rels = _merge_relationships(existing_rels, new_rels)

    # Write merged output
    output_dir.mkdir(parents=True, exist_ok=True)
    _write_nodes_csv(merged_nodes, output_dir / "llm_nodes.csv")
    _write_relationships_csv(merged_rels, output_dir / "llm_relationships.csv")

    # Update manifest
    import datetime
    manifest = _load_manifest()
    for result in new_results:
        manifest[result.filename] = DocManifest(
            filename=result.filename,
            content_hash=_file_hash(doc_dir / result.filename),
            extracted_at=datetime.datetime.now().isoformat(),
            entity_count=len(result.entities),
            relationship_count=len(result.relationships),
        )
    _save_manifest(manifest)

    # Write summary
    _write_summary(manifest, output_dir)

    elapsed = time.perf_counter() - t0
    return PipelineResult(
        mode="incremental",
        new_docs=[r.filename for r in new_results],
        skipped_docs=skipped,
        total_entities=len(merged_nodes),
        total_relationships=len(merged_rels),
        merge_map={},
        elapsed_s=elapsed,
    )


def run_full(
    client: LLMClient,
    resolver: EntityResolver | None = None,
    doc_dir: Path | None = None,
    output_dir: Path | None = None,
) -> PipelineResult:
    """Run full extraction: reprocess all documents from scratch."""
    t0 = time.perf_counter()
    doc_dir = doc_dir or DOCS_DIR
    output_dir = output_dir or OUTPUT_DIR
    resolver = resolver or EntityResolver(client, use_llm=True)

    # Build few-shot
    few_shot_text = _build_few_shot(doc_dir)

    # Extract all documents
    all_results: List[ExtractionResult] = []
    all_docs = sorted(doc_dir.glob("*.md"))

    # Skip few-shot docs (they serve as examples)
    top_docs = pick_top_k(2)
    few_shot_names = {dc.filename for dc in top_docs}

    for path in all_docs:
        if path.name in few_shot_names:
            print(f"  [full] Skipping few-shot doc: {path.name}")
            continue
        print(f"  [full] Extracting: {path.name} ...")
        result = extract_one(client, path, few_shot_text)

        # Entity resolution
        doc_content = path.read_text(encoding="utf-8")
        result.entities, result.relationships, _ = resolver.resolve_and_apply(
            result.entities, result.relationships, doc_content
        )
        all_results.append(result)
        print(f"    {len(result.entities)} entities, {len(result.relationships)} relationships")

    # Convert to CSV rows (no merge needed — full replace)
    nodes = _results_to_nodes(all_results)
    rels = _results_to_relationships(all_results)

    # Write output
    output_dir.mkdir(parents=True, exist_ok=True)
    _write_nodes_csv(nodes, output_dir / "llm_nodes.csv")
    _write_relationships_csv(rels, output_dir / "llm_relationships.csv")

    # Update manifest
    import datetime
    manifest: Dict[str, DocManifest] = {}
    for result in all_results:
        manifest[result.filename] = DocManifest(
            filename=result.filename,
            content_hash=_file_hash(doc_dir / result.filename),
            extracted_at=datetime.datetime.now().isoformat(),
            entity_count=len(result.entities),
            relationship_count=len(result.relationships),
        )
    _save_manifest(manifest)
    _write_summary(manifest, output_dir)

    elapsed = time.perf_counter() - t0
    return PipelineResult(
        mode="full",
        new_docs=[r.filename for r in all_results],
        total_entities=len(nodes),
        total_relationships=len(rels),
        elapsed_s=elapsed,
    )


def _build_few_shot(doc_dir: Path) -> str:
    """Build few-shot examples from rule baseline."""
    top_docs = pick_top_k(2)
    few_shot_parts: List[str] = []
    for dc in top_docs:
        doc_path = doc_dir / dc.filename
        if doc_path.exists():
            content = doc_path.read_text(encoding="utf-8")
            few_shot_parts.append(build_entity_few_shot(dc.filename, content))
    return "\n\n" + "=" * 40 + "\n\n".join(few_shot_parts)


def _results_to_nodes(results: List[ExtractionResult]) -> List[Dict[str, str]]:
    """Convert extraction results to node CSV rows."""
    nodes = []
    for result in results:
        for ent in result.entities:
            nodes.append({
                "node_id": f"{ent['label']}:{ent['name']}",
                "label": ent["label"],
                "name": ent["name"],
                "source_files": result.filename,
                "evidence": ent.get("evidence", "")[:200],
            })
    return nodes


def _results_to_relationships(results: List[ExtractionResult]) -> List[Dict[str, str]]:
    """Convert extraction results to relationship CSV rows."""
    # Build name -> label map for ID construction
    name_map: Dict[str, str] = {}
    for result in results:
        for ent in result.entities:
            name_map[ent["name"]] = f"{ent['label']}:{ent['name']}"

    rels = []
    for result in results:
        for rel in result.relationships:
            start_full = name_map.get(rel["from_entity"], rel["from_entity"])
            end_full = name_map.get(rel["to_entity"], rel["to_entity"])
            rels.append({
                "start_id": start_full,
                "end_id": end_full,
                "type": rel["relation_type"],
                "source_file": result.filename,
                "evidence": rel.get("evidence", "")[:200],
            })
    return rels


def _write_nodes_csv(nodes: List[Dict[str, str]], path: Path) -> None:
    fieldnames = ["node_id", "label", "name", "source_files", "evidence"]
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for node in sorted(nodes, key=lambda n: (n["label"], n["name"])):
            writer.writerow(node)


def _write_relationships_csv(rels: List[Dict[str, str]], path: Path) -> None:
    fieldnames = ["start_id", "end_id", "type", "source_file", "evidence"]
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for rel in sorted(rels, key=lambda r: (r["type"], r["start_id"], r["end_id"])):
            writer.writerow(rel)


def _write_summary(manifest: Dict[str, DocManifest], output_dir: Path) -> None:
    summary = {
        "total_docs": len(manifest),
        "total_entities": sum(m.entity_count for m in manifest.values()),
        "total_relationships": sum(m.relationship_count for m in manifest.values()),
        "per_doc": [
            {
                "filename": m.filename,
                "content_hash": m.content_hash,
                "extracted_at": m.extracted_at,
                "entities": m.entity_count,
                "relationships": m.relationship_count,
            }
            for m in manifest.values()
        ],
    }
    with open(output_dir / "llm_extraction_summary.json", "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)


def print_pipeline_result(result: PipelineResult) -> None:
    """Print human-readable pipeline result."""
    print(f"\n{'=' * 60}")
    print(f"Pipeline: {result.mode}")
    print(f"{'=' * 60}")
    if result.new_docs:
        print(f"  New/changed docs: {len(result.new_docs)}")
        for doc in result.new_docs:
            print(f"    + {doc}")
    if result.skipped_docs:
        print(f"  Skipped (unchanged): {len(result.skipped_docs)}")
    print(f"  Total entities: {result.total_entities}")
    print(f"  Total relationships: {result.total_relationships}")
    if result.merge_map:
        print(f"  Entity merges: {len(result.merge_map)}")
        for alias, canonical in list(result.merge_map.items())[:10]:
            print(f"    {alias} -> {canonical}")
    print(f"  Elapsed: {result.elapsed_s:.1f}s")
    print(f"{'=' * 60}")
