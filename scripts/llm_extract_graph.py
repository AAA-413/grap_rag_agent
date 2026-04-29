"""
LLM Extraction Agent for enterprise document graph construction.

This script asks Bailian/qwen to extract graph nodes and relationships from
Markdown enterprise documents, then compares the LLM extraction with the
deterministic rule-based baseline in graph_output/.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Set, Tuple

from llm_graph_qa import BailianChatClient, LLMConfig, SCHEMA_TEXT, extract_json_object


ROOT = Path(__file__).resolve().parents[1]
DOCS_DIR = ROOT / "enterprise_docs"
RULE_OUTPUT = ROOT / "graph_output"
LLM_OUTPUT = ROOT / "llm_graph_output"

ALLOWED_LABELS = {
    "Service",
    "API",
    "DatabaseTable",
    "ErrorCode",
    "Runbook",
    "Incident",
    "Solution",
    "Team",
}

ALLOWED_RELATIONSHIPS = {
    "OWNS",
    "EXPOSES_API",
    "DEPENDS_ON",
    "CALLS_API",
    "READS_TABLE",
    "WRITES_TABLE",
    "HAS_ERROR",
    "AFFECTS",
    "HAS_RUNBOOK",
    "FIXED_BY",
    "RELATED_TO_INCIDENT",
}

SERVICE_ALIASES = {
    "订单服务": "OrderService",
    "支付服务": "PaymentService",
    "库存服务": "InventoryService",
    "履约服务": "FulfillmentService",
}


@dataclass
class ExtractedNode:
    label: str
    name: str
    description: str = ""
    source_files: Set[str] = field(default_factory=set)
    evidence: List[str] = field(default_factory=list)

    @property
    def node_id(self) -> str:
        return f"{self.label}:{self.name}"


@dataclass(frozen=True)
class ExtractedRelationship:
    start_label: str
    start_name: str
    type: str
    end_label: str
    end_name: str
    source_file: str
    evidence: str

    @property
    def start_id(self) -> str:
        return f"{self.start_label}:{self.start_name}"

    @property
    def end_id(self) -> str:
        return f"{self.end_label}:{self.end_name}"

    @property
    def key(self) -> Tuple[str, str, str]:
        return (self.start_id, self.type, self.end_id)


def normalize_name(label: str, name: str) -> str:
    name = str(name).strip().strip("`")
    if label == "Service":
        return SERVICE_ALIASES.get(name, name)
    if label == "Team":
        return "SRE 值班组" if name == "SRE值班组" else name
    return name


def compact(value: str, limit: int = 240) -> str:
    value = re.sub(r"\s+", " ", str(value).strip())
    return value[:limit]


def prompt_for_document(source_file: str, content: str) -> str:
    return f"""
你是 LLM Extraction Agent，任务是从企业 Markdown 文档中抽取知识图谱节点和关系。

必须遵守：
1. 只抽取文档中有明确证据的内容，不要根据常识补全。
2. 节点 label 和关系 type 只能使用给定 Schema。
3. 所有 name 必须尽量使用文档中的规范表达，例如服务用 OrderService，表用 payment_callback_log。
4. 每个节点和关系必须提供 evidence，evidence 是文档原文中的短证据。
5. 返回严格 JSON，不要 Markdown。

Schema:
{SCHEMA_TEXT}

返回格式：
{{
  "nodes": [
    {{
      "label": "Service",
      "name": "PaymentService",
      "description": "支付服务负责...",
      "evidence": "支付服务 PaymentService ..."
    }}
  ],
  "relationships": [
    {{
      "start_label": "Service",
      "start_name": "PaymentService",
      "type": "EXPOSES_API",
      "end_label": "API",
      "end_name": "/api/payment/callback",
      "evidence": "主要接口：..."
    }}
  ]
}}

文档文件名：
{source_file}

文档内容：
{content}
"""


def validate_payload(payload: Dict[str, Any], source_file: str) -> tuple[Dict[str, ExtractedNode], List[ExtractedRelationship], List[str]]:
    nodes: Dict[str, ExtractedNode] = {}
    relationships: List[ExtractedRelationship] = []
    warnings: List[str] = []

    def add_node(label: str, name: str, description: str = "", evidence: str = "") -> None:
        if label not in ALLOWED_LABELS:
            warnings.append(f"{source_file}: skip invalid node label {label}")
            return
        name = normalize_name(label, name)
        if not name:
            return
        key = f"{label}:{name}"
        if key not in nodes:
            nodes[key] = ExtractedNode(label=label, name=name)
        nodes[key].source_files.add(source_file)
        if description and not nodes[key].description:
            nodes[key].description = compact(description)
        if evidence:
            ev = compact(evidence)
            if ev not in nodes[key].evidence:
                nodes[key].evidence.append(ev)

    for raw_node in payload.get("nodes", []):
        if not isinstance(raw_node, dict):
            continue
        add_node(
            str(raw_node.get("label", "")),
            str(raw_node.get("name", "")),
            str(raw_node.get("description", "")),
            str(raw_node.get("evidence", "")),
        )

    for raw_rel in payload.get("relationships", []):
        if not isinstance(raw_rel, dict):
            continue
        rel_type = str(raw_rel.get("type", "")).strip()
        if rel_type not in ALLOWED_RELATIONSHIPS:
            warnings.append(f"{source_file}: skip invalid relationship type {rel_type}")
            continue
        start_label = str(raw_rel.get("start_label", "")).strip()
        end_label = str(raw_rel.get("end_label", "")).strip()
        if start_label not in ALLOWED_LABELS or end_label not in ALLOWED_LABELS:
            warnings.append(f"{source_file}: skip relationship with invalid labels {start_label}->{end_label}")
            continue
        start_name = normalize_name(start_label, str(raw_rel.get("start_name", "")))
        end_name = normalize_name(end_label, str(raw_rel.get("end_name", "")))
        if not start_name or not end_name:
            continue
        evidence = compact(str(raw_rel.get("evidence", "")))
        add_node(start_label, start_name, evidence=evidence)
        add_node(end_label, end_name, evidence=evidence)
        relationships.append(
            ExtractedRelationship(
                start_label=start_label,
                start_name=start_name,
                type=rel_type,
                end_label=end_label,
                end_name=end_name,
                source_file=source_file,
                evidence=evidence,
            )
        )

    return nodes, relationships, warnings


def extract_documents(limit: int | None = None) -> tuple[Dict[str, ExtractedNode], Dict[Tuple[str, str, str], ExtractedRelationship], List[Dict[str, Any]]]:
    config = LLMConfig.from_env()
    client = BailianChatClient(config)

    all_nodes: Dict[str, ExtractedNode] = {}
    all_relationships: Dict[Tuple[str, str, str], ExtractedRelationship] = {}
    raw_records: List[Dict[str, Any]] = []

    paths = sorted(DOCS_DIR.glob("*.md"))
    if limit:
        paths = paths[:limit]

    for path in paths:
        print(f"LLM extracting: {path.name}")
        content = path.read_text(encoding="utf-8")
        response = client.chat([{"role": "user", "content": prompt_for_document(path.name, content)}], temperature=0.0)
        payload = extract_json_object(response)
        nodes, relationships, warnings = validate_payload(payload, path.name)
        raw_records.append({"source_file": path.name, "payload": payload, "warnings": warnings})

        for key, node in nodes.items():
            if key not in all_nodes:
                all_nodes[key] = node
            else:
                all_nodes[key].source_files.update(node.source_files)
                for evidence in node.evidence:
                    if evidence not in all_nodes[key].evidence:
                        all_nodes[key].evidence.append(evidence)
                if node.description and not all_nodes[key].description:
                    all_nodes[key].description = node.description

        for rel in relationships:
            all_relationships.setdefault(rel.key, rel)

        print(f"  nodes={len(nodes)} relationships={len(relationships)} warnings={len(warnings)}")

    return all_nodes, all_relationships, raw_records


def read_rule_nodes() -> Set[str]:
    path = RULE_OUTPUT / "nodes.csv"
    if not path.exists():
        return set()
    with path.open("r", encoding="utf-8", newline="") as file:
        return {row["node_id"] for row in csv.DictReader(file)}


def read_rule_relationships() -> Set[Tuple[str, str, str]]:
    path = RULE_OUTPUT / "relationships.csv"
    if not path.exists():
        return set()
    with path.open("r", encoding="utf-8", newline="") as file:
        return {(row["start_id"], row["type"], row["end_id"]) for row in csv.DictReader(file)}


def write_outputs(
    nodes: Dict[str, ExtractedNode],
    relationships: Dict[Tuple[str, str, str], ExtractedRelationship],
    raw_records: List[Dict[str, Any]],
) -> None:
    LLM_OUTPUT.mkdir(parents=True, exist_ok=True)

    with (LLM_OUTPUT / "llm_nodes.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=["node_id", "label", "name", "description", "source_files", "evidence"])
        writer.writeheader()
        for node in sorted(nodes.values(), key=lambda n: (n.label, n.name)):
            writer.writerow(
                {
                    "node_id": node.node_id,
                    "label": node.label,
                    "name": node.name,
                    "description": node.description,
                    "source_files": ";".join(sorted(node.source_files)),
                    "evidence": " | ".join(node.evidence[:3]),
                }
            )

    with (LLM_OUTPUT / "llm_relationships.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=["start_id", "type", "end_id", "source_file", "evidence"])
        writer.writeheader()
        for rel in sorted(relationships.values(), key=lambda r: (r.type, r.start_id, r.end_id)):
            writer.writerow(
                {
                    "start_id": rel.start_id,
                    "type": rel.type,
                    "end_id": rel.end_id,
                    "source_file": rel.source_file,
                    "evidence": rel.evidence,
                }
            )

    (LLM_OUTPUT / "raw_llm_extraction.json").write_text(
        json.dumps(raw_records, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    rule_nodes = read_rule_nodes()
    rule_relationships = read_rule_relationships()
    llm_nodes = set(nodes)
    llm_relationships = set(relationships)

    report = {
        "llm_node_count": len(llm_nodes),
        "rule_node_count": len(rule_nodes),
        "node_overlap": len(llm_nodes & rule_nodes),
        "llm_only_nodes": sorted(llm_nodes - rule_nodes)[:50],
        "rule_only_nodes": sorted(rule_nodes - llm_nodes)[:50],
        "llm_relationship_count": len(llm_relationships),
        "rule_relationship_count": len(rule_relationships),
        "relationship_overlap": len(llm_relationships & rule_relationships),
        "llm_only_relationships": [list(item) for item in sorted(llm_relationships - rule_relationships)[:50]],
        "rule_only_relationships": [list(item) for item in sorted(rule_relationships - llm_relationships)[:50]],
    }
    if rule_nodes:
        report["node_recall_against_rule"] = round(report["node_overlap"] / len(rule_nodes), 4)
    if rule_relationships:
        report["relationship_recall_against_rule"] = round(report["relationship_overlap"] / len(rule_relationships), 4)

    (LLM_OUTPUT / "comparison_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description="LLM entity/relation extraction agent")
    parser.add_argument("--limit", type=int, default=None, help="Only process the first N documents")
    args = parser.parse_args()
    try:
        nodes, relationships, raw_records = extract_documents(limit=args.limit)
        write_outputs(nodes, relationships, raw_records)
    except Exception as exc:
        print(f"LLM 抽取失败：{exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()

