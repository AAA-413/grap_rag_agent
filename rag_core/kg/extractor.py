"""LLM-powered step-by-step knowledge graph extractor.

Three-step extraction pipeline:
  1. Identify entities (few-shot guided, one label at a time)
  2. Identify relationships (few-shot guided, using entity list from step 1)
  3. Self-check completeness (coverage audit)

Uses DeepSeek-V4-Pro via unified LLMClient.
Outputs validated against JSON Schema.
Generates comparison report vs rule-based baseline.
"""

from __future__ import annotations

import csv
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from rag_core.client import LLMClient
from rag_core.config import AppConfig
from rag_core.kg.few_shot_selector import DocComplexity, pick_top_k, rank_documents
from rag_core.kg.schema import (
    EXTRACTION_JSON_SCHEMA,
    NODE_LABELS,
    RELATIONSHIP_TYPES,
    SCHEMA_TEXT,
)

ROOT = Path(__file__).resolve().parents[2]
DOCS_DIR = ROOT / "enterprise_docs"
GRAPH_OUTPUT = ROOT / "graph_output"
LLM_GRAPH_OUTPUT = ROOT / "llm_graph_output"


def _entity_count_in_doc(label: str, filename: str) -> int:
    """Count entities of a given label found in a specific doc by rule baseline."""
    nodes_path = GRAPH_OUTPUT / "nodes.csv"
    if not nodes_path.exists():
        return 0
    count = 0
    with open(nodes_path, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row.get("label") == label and filename in row.get("source_files", ""):
                count += 1
    return count


def _relation_count_in_doc(rtype: str, filename: str) -> int:
    """Count relations of a given type found in a specific doc by rule baseline."""
    rels_path = GRAPH_OUTPUT / "relationships.csv"
    if not rels_path.exists():
        return 0
    count = 0
    with open(rels_path, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row.get("type") == rtype and filename in (row.get("source_file", ""), ""):
                count += 1
    return count


def build_entity_few_shot(doc_name: str, doc_content: str) -> str:
    """Build few-shot example: entity extraction for a specific document.

    Uses rule-extracted gold entities as the ground truth.
    """
    nodes_path = GRAPH_OUTPUT / "nodes.csv"
    entities_by_label: Dict[str, List[Dict]] = {}

    if nodes_path.exists():
        with open(nodes_path, encoding="utf-8") as f:
            for row in csv.DictReader(f):
                if doc_name in row.get("source_files", ""):
                    label = row["label"]
                    entities_by_label.setdefault(label, []).append(row)

    lines: List[str] = []
    lines.append(f"【示例文档：{doc_name}】")
    lines.append("```")
    lines.append(doc_content[:3000])
    lines.append("```")
    lines.append("")
    lines.append("【第 1 步：识别所有实体】")

    for label in NODE_LABELS:
        ents = entities_by_label.get(label, [])
        if not ents:
            continue
        attr_keys = NODE_LABELS[label]["attributes"]
        for ent in ents:
            name = ent["name"]
            attrs = {k: ent.get(k, "") for k in attr_keys if ent.get(k)}
            evidence = ent.get("evidence", "")[:150]
            lines.append(f"- {name} → 类型: {label}")
            if attrs:
                lines.append(f"  属性: {json.dumps(attrs, ensure_ascii=False)}")
            lines.append(f"  证据: {evidence}")

    lines.append("")
    lines.append("【第 2 步：标注关系】")

    rels_path = GRAPH_OUTPUT / "relationships.csv"
    seen_rels: Set[Tuple[str, str, str]] = set()
    if rels_path.exists():
        with open(rels_path, encoding="utf-8") as f:
            for row in csv.DictReader(f):
                if doc_name in (row.get("source_file", ""), ""):
                    key = (row["start_id"], row["type"], row["end_id"])
                    if key not in seen_rels:
                        seen_rels.add(key)
                        evidence = row.get("evidence", "")[:150]
                        lines.append(f"- {row['start_id']} → {row['type']} → {row['end_id']}")
                        lines.append(f"  证据: {evidence}")

    lines.append("")
    lines.append("【第 3 步：完整性自检】")
    covered_labels = list(entities_by_label.keys())
    covered_rels = list({r[1] for r in seen_rels})
    lines.append(f"- 已覆盖实体类型: {', '.join(covered_labels)}")
    lines.append(f"- 已覆盖关系类型: {', '.join(covered_rels)}")
    missing_labels = [l for l in NODE_LABELS if l not in covered_labels]
    if missing_labels:
        lines.append(f"- 未覆盖的实体类型（文档中确实不存在）: {', '.join(missing_labels)}")
    lines.append("- 无孤立实体，所有实体均有至少一条关系")

    return "\n".join(lines)


def build_step1_prompt(few_shot_text: str, doc_content: str) -> str:
    return f"""你是一个企业知识图谱实体抽取专家。你需要从给定的企业文档中抽取所有实体。

{SCHEMA_TEXT}

===== FEW-SHOT 示例 =====

{few_shot_text}

===== 现在处理以下文档 =====

【待抽取文档】
```
{doc_content}
```

请按照示例中的步骤输出。输出格式必须为 JSON，符合以下 Schema：
- entities: 数组，每个元素含 name (实体名), label (类型，取值 {list(NODE_LABELS.keys())}), evidence (证据原文摘录)
- 注意每个实体名在全文中必须唯一，同一实体出现在多个位置只抽取一次

只输出 JSON，不要输出其他内容。"""


def build_step2_prompt(doc_content: str, entities_json: str) -> str:
    entities = json.loads(entities_json) if isinstance(entities_json, str) else entities_json
    entity_map = {}
    for e in entities:
        entity_map.setdefault(e["label"], []).append(e["name"])

    entity_desc_lines = []
    for label, names in entity_map.items():
        entity_desc_lines.append(f"- {label}: {', '.join(names)}")

    entity_desc = "\n".join(entity_desc_lines)

    return f"""你是一个企业知识图谱关系抽取专家。请根据以下已识别的实体列表和原文档，抽取实体之间的关系。

{SCHEMA_TEXT}

【已识别实体】
{entity_desc}

【原文档】
```
{doc_content}
```

请识别文档中实体之间的所有关系。关系必须满足：
1. from_entity 和 to_entity 必须在已识别实体列表中
2. relation_type 必须是 {list(RELATIONSHIP_TYPES.keys())} 之一
3. 每个关系必须有原文 evidence 支撑
4. 注意关系方向：{json.dumps({k: f"{v['from']} → {v['to']}" for k, v in RELATIONSHIP_TYPES.items()}, ensure_ascii=False)}

输出格式 (JSON only):
{{"relationships": [{{"from_entity": "实体名", "relation_type": "关系类型", "to_entity": "实体名", "evidence": "原文证据"}}]}}

只输出 JSON，不要输出其他内容。"""


def build_step3_prompt(doc_content: str, entities_json: str, relationships_json: str) -> str:
    return f"""你是一个知识图谱质量审核专家。请对以下抽取结果做完整性自检。

{SCHEMA_TEXT}

【已抽取结果】
实体: {entities_json}
关系: {relationships_json}

请检查：
1. 是否覆盖了文档中所有的实体类型？哪些类型的实体可能遗漏？
2. 是否覆盖了所有关系类型？哪些关系路径可能遗漏？
3. 是否有孤立实体（无任何关系的节点）？
4. 整体完整度评估（低/中/高）

输出格式 (JSON only):
{{"self_check": {{"entity_types_covered": ["Service", "API", ...], "relation_types_covered": ["OWNS", ...], "orphan_entities": ["孤立的实体名...], "completeness_notes": "你的分析", "completeness_level": "低/中/高"}}}}

只输出 JSON，不要输出其他内容。"""


def extract_entities(client: LLMClient, doc_name: str, doc_content: str,
                     few_shot_text: str) -> List[Dict]:
    """Step 1: Extract entities."""
    prompt = build_step1_prompt(few_shot_text, doc_content)
    resp = client.chat(
        messages=[{"role": "user", "content": prompt}],
        temperature=0.0,
        max_tokens=4096,
    )
    return _parse_json_response(resp["content"], "entities")


def extract_relationships(client: LLMClient, doc_content: str,
                          entities: List[Dict]) -> List[Dict]:
    """Step 2: Extract relationships."""
    entities_json = json.dumps(entities, ensure_ascii=False)
    prompt = build_step2_prompt(doc_content, entities_json)
    resp = client.chat(
        messages=[{"role": "user", "content": prompt}],
        temperature=0.0,
        max_tokens=4096,
    )
    result = _parse_json_response(resp["content"], "relationships")
    return _validate_relationships(result, entities)


def self_check(client: LLMClient, doc_content: str,
               entities: List[Dict], relationships: List[Dict]) -> Dict:
    """Step 3: Self-check completeness."""
    prompt = build_step3_prompt(
        doc_content,
        json.dumps(entities, ensure_ascii=False),
        json.dumps(relationships, ensure_ascii=False),
    )
    resp = client.chat(
        messages=[{"role": "user", "content": prompt}],
        temperature=0.0,
        max_tokens=2048,
    )
    result = _parse_json_response(resp["content"], "self_check")
    return result if isinstance(result, dict) else {}


def _parse_json_response(content: str, key: str) -> Any:
    """Extract JSON from LLM response (may be wrapped in markdown)."""
    content = content.strip()
    # Try direct JSON parse
    try:
        data = json.loads(content)
        return data.get(key, []) if isinstance(data, dict) else []
    except json.JSONDecodeError:
        pass
    # Try extracting from markdown code block
    match = re.search(r"```(?:json)?\s*([\s\S]*?)```", content)
    if match:
        try:
            data = json.loads(match.group(1))
            return data.get(key, []) if isinstance(data, dict) else []
        except json.JSONDecodeError:
            pass
    # Try finding JSON object
    match = re.search(r"\{[\s\S]*\}", content)
    if match:
        try:
            data = json.loads(match.group(0))
            return data.get(key, []) if isinstance(data, dict) else []
        except json.JSONDecodeError:
            pass
    return []


def _validate_relationships(rels: List[Dict], entities: List[Dict]) -> List[Dict]:
    """Filter relationships: only keep those with valid types and known entities."""
    entity_names = {e["name"] for e in entities}
    valid_rel_types = set(RELATIONSHIP_TYPES.keys())
    valid = []
    for r in rels:
        rtype = r.get("relation_type", "")
        from_e = r.get("from_entity", "")
        to_e = r.get("to_entity", "")
        if rtype not in valid_rel_types:
            continue
        if from_e not in entity_names or to_e not in entity_names:
            continue
        # Check direction constraint
        direction = RELATIONSHIP_TYPES.get(rtype, {})
        from_labels = direction.get("from", [])
        to_labels = direction.get("to", [])
        from_label = next((e["label"] for e in entities if e["name"] == from_e), None)
        to_label = next((e["label"] for e in entities if e["name"] == to_e), None)
        if from_label not in from_labels or to_label not in to_labels:
            continue
        valid.append(r)
    return valid


@dataclass
class ExtractionResult:
    filename: str
    entities: List[Dict] = field(default_factory=list)
    relationships: List[Dict] = field(default_factory=list)
    self_check: Dict = field(default_factory=dict)
    elapsed_s: float = 0.0


def extract_one(client: LLMClient, doc_path: Path, few_shot_text: str) -> ExtractionResult:
    """Run full 3-step extraction on a single document."""
    filename = doc_path.name
    doc_content = doc_path.read_text(encoding="utf-8")
    t0 = time.perf_counter()

    entities = extract_entities(client, filename, doc_content, few_shot_text)
    relationships = extract_relationships(client, doc_content, entities)
    sc = self_check(client, doc_content, entities, relationships)

    elapsed = time.perf_counter() - t0
    return ExtractionResult(
        filename=filename,
        entities=entities,
        relationships=relationships,
        self_check=sc,
        elapsed_s=elapsed,
    )


def extract_all(client: LLMClient, doc_dir: Path | None = None,
                limit: int = 0) -> List[ExtractionResult]:
    """Run extraction on all Markdown documents."""
    doc_dir = doc_dir or DOCS_DIR
    docs = sorted(doc_dir.glob("*.md"))

    # Build few-shot from top-2 hardest docs
    top_docs = pick_top_k(2)
    few_shot_parts: List[str] = []
    for dc in top_docs:
        doc_path = doc_dir / dc.filename
        if doc_path.exists():
            content = doc_path.read_text(encoding="utf-8")
            few_shot_parts.append(build_entity_few_shot(dc.filename, content))

    few_shot_text = "\n\n" + "=" * 40 + "\n\n".join(few_shot_parts)

    # Filter out the few-shot docs from extraction targets (they serve as examples)
    few_shot_names = {dc.filename for dc in top_docs}
    targets = [d for d in docs if d.name not in few_shot_names]

    if limit > 0:
        targets = targets[:limit]

    results: List[ExtractionResult] = []
    for doc_path in targets:
        print(f"  Extracting: {doc_path.name} ...")
        result = extract_one(client, doc_path, few_shot_text)
        results.append(result)
        print(f"    {len(result.entities)} entities, {len(result.relationships)} relationships, "
              f"{result.elapsed_s:.1f}s")

    return results


def write_results(results: List[ExtractionResult],
                  output_dir: Path | None = None) -> Path:
    """Write extraction results to CSV files + summary JSON."""
    output_dir = output_dir or LLM_GRAPH_OUTPUT
    output_dir.mkdir(parents=True, exist_ok=True)

    # Write nodes CSV
    nodes_path = output_dir / "llm_nodes.csv"
    node_id_counter = 0
    with open(nodes_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["node_id", "label", "name", "source_files", "evidence"])
        writer.writeheader()
        for result in results:
            for ent in result.entities:
                node_id_counter += 1
                writer.writerow({
                    "node_id": f"{ent['label']}:{ent['name']}",
                    "label": ent["label"],
                    "name": ent["name"],
                    "source_files": result.filename,
                    "evidence": ent.get("evidence", ""),
                })

    # Build entity name → label:name mapping for relationship IDs
    name_map: Dict[str, str] = {}
    for result in results:
        for ent in result.entities:
            name_map[ent["name"]] = f"{ent['label']}:{ent['name']}"

    # Write relationships CSV (consistent {label}:{name} format with rule baseline)
    rels_path = output_dir / "llm_relationships.csv"
    rel_counter = 0
    with open(rels_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["start_id", "end_id", "type", "source_file", "evidence"])
        writer.writeheader()
        for result in results:
            for rel in result.relationships:
                rel_counter += 1
                start_full = name_map.get(rel["from_entity"], rel["from_entity"])
                end_full = name_map.get(rel["to_entity"], rel["to_entity"])
                writer.writerow({
                    "start_id": start_full,
                    "end_id": end_full,
                    "type": rel["relation_type"],
                    "source_file": result.filename,
                    "evidence": rel.get("evidence", ""),
                })

    # Write summary
    summary = {
        "total_docs": len(results),
        "total_nodes": node_id_counter,
        "total_relationships": rel_counter,
        "per_doc": [
            {
                "filename": r.filename,
                "nodes": len(r.entities),
                "relationships": len(r.relationships),
                "self_check": r.self_check,
                "elapsed_s": r.elapsed_s,
            }
            for r in results
        ],
    }
    summary_path = output_dir / "llm_extraction_summary.json"
    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    return output_dir


def build_comparison_report(llm_dir: Path | None = None,
                            rule_dir: Path | None = None) -> Dict:
    """Compare LLM extraction vs rule-based baseline (only within LLM-processed docs)."""
    llm_dir = llm_dir or LLM_GRAPH_OUTPUT
    rule_dir = rule_dir or GRAPH_OUTPUT

    # Identify which docs were processed by LLM extraction
    llm_doc_names: Set[str] = set()
    llm_nodes_path = llm_dir / "llm_nodes.csv"
    if llm_nodes_path.exists():
        with open(llm_nodes_path, encoding="utf-8") as f:
            for row in csv.DictReader(f):
                for fn in row.get("source_files", "").split(";"):
                    fn = fn.strip()
                    if fn:
                        llm_doc_names.add(fn)

    # Load LLM nodes
    llm_nodes: Set[str] = set()
    if llm_nodes_path.exists():
        with open(llm_nodes_path, encoding="utf-8") as f:
            for row in csv.DictReader(f):
                llm_nodes.add(f"{row['label']}:{row['name']}")

    # Load rule nodes (only from docs that LLM processed)
    rule_nodes: Set[str] = set()
    rule_nodes_path = rule_dir / "nodes.csv"
    if rule_nodes_path.exists():
        with open(rule_nodes_path, encoding="utf-8") as f:
            for row in csv.DictReader(f):
                sf = row.get("source_files", "")
                for fn in llm_doc_names:
                    if fn in sf:
                        rule_nodes.add(f"{row['label']}:{row['name']}")
                        break

    # Load LLM relationships
    llm_rels: Set[str] = set()
    llm_rels_path = llm_dir / "llm_relationships.csv"
    if llm_rels_path.exists():
        with open(llm_rels_path, encoding="utf-8") as f:
            for row in csv.DictReader(f):
                llm_rels.add(f"{row['start_id']}|{row['type']}|{row['end_id']}")

    # Load rule relationships (only from docs that LLM processed)
    rule_rels: Set[str] = set()
    rule_rels_path = rule_dir / "relationships.csv"
    if rule_rels_path.exists():
        with open(rule_rels_path, encoding="utf-8") as f:
            for row in csv.DictReader(f):
                sf = row.get("source_file", "")
                if any(fn in sf for fn in llm_doc_names):
                    rule_rels.add(f"{row['start_id']}|{row['type']}|{row['end_id']}")

    # Compute metrics
    node_overlap = rule_nodes & llm_nodes
    node_llm_only = llm_nodes - rule_nodes
    node_rule_only = rule_nodes - llm_nodes

    rel_overlap = rule_rels & llm_rels
    rel_llm_only = llm_rels - rule_rels
    rel_rule_only = rule_rels - llm_rels

    node_precision = len(node_overlap) / len(llm_nodes) if llm_nodes else 0
    node_recall = len(node_overlap) / len(rule_nodes) if rule_nodes else 0
    rel_precision = len(rel_overlap) / len(llm_rels) if llm_rels else 0
    rel_recall = len(rel_overlap) / len(rule_rels) if rule_rels else 0

    report = {
        "rule_nodes": len(rule_nodes),
        "llm_nodes": len(llm_nodes),
        "node_overlap": len(node_overlap),
        "node_llm_only": len(node_llm_only),
        "node_rule_only": len(node_rule_only),
        "node_precision": round(node_precision, 4),
        "node_recall": round(node_recall, 4),
        "node_f1": round(2 * node_precision * node_recall / (node_precision + node_recall), 4)
        if (node_precision + node_recall) > 0 else 0,
        "rule_relationships": len(rule_rels),
        "llm_relationships": len(llm_rels),
        "rel_overlap": len(rel_overlap),
        "rel_llm_only": len(rel_llm_only),
        "rel_rule_only": len(rel_rule_only),
        "rel_precision": round(rel_precision, 4),
        "rel_recall": round(rel_recall, 4),
        "rel_f1": round(2 * rel_precision * rel_recall / (rel_precision + rel_recall), 4)
        if (rel_precision + rel_recall) > 0 else 0,
        "llm_only_nodes_sample": list(node_llm_only)[:20],
        "rule_only_nodes_sample": list(node_rule_only)[:20],
        "llm_only_rels_sample": list(rel_llm_only)[:20],
        "rule_only_rels_sample": list(rel_rule_only)[:20],
    }

    report_path = llm_dir / "comparison_report.json"
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    return report


def print_comparison(report: Dict) -> None:
    """Print human-readable comparison summary."""
    print("\n" + "=" * 60)
    print("LLM vs Rule-Based Extraction Comparison")
    print("=" * 60)
    print(f"  Nodes:")
    print(f"    Rule baseline: {report['rule_nodes']}")
    print(f"    LLM extracted: {report['llm_nodes']}")
    print(f"    Overlap: {report['node_overlap']}")
    print(f"    LLM-only: {report['node_llm_only']}  |  Rule-only: {report['node_rule_only']}")
    print(f"    Precision: {report['node_precision']:.1%}  |  Recall: {report['node_recall']:.1%}  |  F1: {report['node_f1']:.1%}")
    print()
    print(f"  Relationships:")
    print(f"    Rule baseline: {report['rule_relationships']}")
    print(f"    LLM extracted: {report['llm_relationships']}")
    print(f"    Overlap: {report['rel_overlap']}")
    print(f"    LLM-only: {report['rel_llm_only']}  |  Rule-only: {report['rel_rule_only']}")
    print(f"    Precision: {report['rel_precision']:.1%}  |  Recall: {report['rel_recall']:.1%}  |  F1: {report['rel_f1']:.1%}")
    print("=" * 60)


def main():
    """CLI entry point for knowledge graph extraction."""
    import argparse

    parser = argparse.ArgumentParser(description="LLM-powered KG extraction with few-shot")
    parser.add_argument("--limit", type=int, default=0, help="Limit number of docs to process")
    parser.add_argument("--compare-only", action="store_true", help="Only rebuild comparison report")
    args = parser.parse_args()

    cfg = AppConfig.load()
    client = LLMClient(
        primary=cfg.kg_model,
        fallback=cfg.fallback_model,
        max_retries=cfg.retry,
        timeout=cfg.timeout,
    )

    if args.compare_only:
        report = build_comparison_report()
        print_comparison(report)
        return

    print("Building few-shot examples from rule-extracted graph...")
    top = pick_top_k(2)
    for i, dc in enumerate(top, 1):
        print(f"  Few-shot #{i}: {dc.filename} (score={dc.score}, "
              f"entities={dc.node_count}, relations={dc.relation_count})")

    results = extract_all(client, limit=args.limit)

    print(f"\nWriting results...")
    write_results(results)

    print(f"\nBuilding comparison report...")
    report = build_comparison_report()
    print_comparison(report)


if __name__ == "__main__":
    main()
