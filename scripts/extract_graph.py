"""
Rule-based graph extractor for the enterprise-document Graph RAG demo.

The goal of this script is to provide a small, deterministic baseline:
read Markdown documents, extract enterprise entities and relationships, and
generate Neo4j import artifacts. A later LLM-based extractor can be evaluated
against this baseline.
"""

from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple


ROOT = Path(__file__).resolve().parents[1]
DOCS_DIR = ROOT / "enterprise_docs"
OUTPUT_DIR = ROOT / "graph_output"


SERVICE_ALIASES = {
    "订单服务": "OrderService",
    "支付服务": "PaymentService",
    "库存服务": "InventoryService",
    "履约服务": "FulfillmentService",
}

KNOWN_SERVICES = {
    "OrderService",
    "PaymentService",
    "InventoryService",
    "FulfillmentService",
    "AppGateway",
    "CustomerServiceConsole",
}

KNOWN_TEAMS = {
    "交易研发组",
    "支付研发组",
    "供应链研发组",
    "履约研发组",
    "SRE 值班组",
    "SRE值班组",
    "数据平台组",
    "客服运营组",
}

KNOWN_TABLES = {
    "order_main",
    "order_status_history",
    "payment_order",
    "payment_callback_log",
    "inventory_reservation",
    "fulfillment_order",
}

SOLUTION_TO_TOOL = {
    "重放支付回调": "payment-callback-replay-job",
    "补偿订单状态": "order-status-compensation-job",
    "扩容 PaymentService 实例": "",
    "增加队列削峰能力": "",
}

API_RE = re.compile(r"`(/api/[A-Za-z0-9_/\-]+)`|(/api/[A-Za-z0-9_/\-]+)")
TABLE_RE = re.compile(r"(?<![A-Za-z0-9_])([a-z][a-z0-9_]*_[a-z0-9_]+)(?![A-Za-z0-9_])")
ERROR_RE = re.compile(
    r"`([A-Z][A-Z0-9]+(?:_[A-Z0-9]+){2,})`|"
    r"(?<![A-Za-z0-9_])([A-Z][A-Z0-9]+(?:_[A-Z0-9]+){2,})(?![A-Za-z0-9_])"
)
SERVICE_RE = re.compile(r"\b[A-Z][A-Za-z]+Service\b|\bAppGateway\b|\bCustomerServiceConsole\b")
INCIDENT_RE = re.compile(r"INC-\d{8}-\d{3}")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")


def clean_text(value: str) -> str:
    value = value.replace("\ufeff", "").strip()
    value = re.sub(r"^[\-\*\d\.\s]+", "", value)
    value = value.replace("`", "").strip()
    return value


def one_line(value: str) -> str:
    return re.sub(r"\s+", " ", clean_text(value))


def normalize_team(name: str) -> str:
    return "SRE 值班组" if name == "SRE值班组" else name


def node_id(label: str, name: str) -> str:
    return f"{label}:{name}"


@dataclass
class Node:
    label: str
    name: str
    description: str = ""
    owner: str = ""
    domain: str = ""
    incident_id: str = ""
    tool: str = ""
    source_files: Set[str] = field(default_factory=set)
    evidence: List[str] = field(default_factory=list)

    @property
    def id(self) -> str:
        return node_id(self.label, self.name)

    def merge(
        self,
        description: str = "",
        owner: str = "",
        domain: str = "",
        incident_id: str = "",
        tool: str = "",
        source_file: str = "",
        evidence: str = "",
    ) -> None:
        if description and not self.description:
            self.description = description
        if owner and not self.owner:
            self.owner = owner
        if domain and not self.domain:
            self.domain = domain
        if incident_id and not self.incident_id:
            self.incident_id = incident_id
        if tool and not self.tool:
            self.tool = tool
        if source_file:
            self.source_files.add(source_file)
        if evidence:
            compact = one_line(evidence)
            if compact and compact not in self.evidence:
                self.evidence.append(compact)

    def row(self) -> Dict[str, str]:
        return {
            "node_id": self.id,
            "label": self.label,
            "name": self.name,
            "description": self.description,
            "owner": self.owner,
            "domain": self.domain,
            "incident_id": self.incident_id,
            "tool": self.tool,
            "source_files": ";".join(sorted(self.source_files)),
            "evidence": " | ".join(self.evidence[:3]),
        }


@dataclass(frozen=True)
class Relationship:
    start_id: str
    end_id: str
    type: str
    source_file: str
    evidence: str

    def row(self) -> Dict[str, str]:
        return {
            "start_id": self.start_id,
            "end_id": self.end_id,
            "type": self.type,
            "source_file": self.source_file,
            "evidence": one_line(self.evidence),
        }


class EnterpriseGraphExtractor:
    def __init__(self, docs_dir: Path) -> None:
        self.docs_dir = docs_dir
        self.nodes: Dict[str, Node] = {}
        self.relationships: Dict[Tuple[str, str, str], Relationship] = {}

    def add_node(
        self,
        label: str,
        name: str,
        description: str = "",
        source_file: str = "",
        evidence: str = "",
        owner: str = "",
        domain: str = "",
        incident_id: str = "",
        tool: str = "",
    ) -> Node:
        name = clean_text(name)
        if not name:
            raise ValueError("node name cannot be empty")
        key = node_id(label, name)
        if key not in self.nodes:
            self.nodes[key] = Node(label=label, name=name)
        self.nodes[key].merge(
            description=one_line(description),
            owner=owner,
            domain=domain,
            incident_id=incident_id,
            tool=tool,
            source_file=source_file,
            evidence=evidence,
        )
        return self.nodes[key]

    def add_relation(
        self,
        start_label: str,
        start_name: str,
        rel_type: str,
        end_label: str,
        end_name: str,
        source_file: str,
        evidence: str,
    ) -> None:
        start = self.add_node(start_label, start_name, source_file=source_file, evidence=evidence)
        end = self.add_node(end_label, end_name, source_file=source_file, evidence=evidence)
        key = (start.id, rel_type, end.id)
        if key not in self.relationships:
            self.relationships[key] = Relationship(
                start_id=start.id,
                end_id=end.id,
                type=rel_type,
                source_file=source_file,
                evidence=one_line(evidence),
            )

    def extract(self) -> None:
        for path in sorted(self.docs_dir.glob("*.md")):
            self.scan_document(path)

    def scan_document(self, path: Path) -> None:
        source_file = path.name
        text = path.read_text(encoding="utf-8")
        lines = text.splitlines()
        title = self.document_title(lines) or path.stem
        doc_type = self.find_metadata(lines, "文档类型")

        current_h2 = ""
        current_service: Optional[str] = None
        current_api: Optional[str] = None
        current_table: Optional[str] = None
        current_error: Optional[str] = None
        current_solution: Optional[str] = None
        current_incident = self.first_match(INCIDENT_RE, text)
        current_runbook = title if doc_type == "Runbook" or "排查手册" in title else None

        if current_runbook:
            self.add_node("Runbook", current_runbook, description=title, source_file=source_file, evidence=title)

        if current_incident:
            self.add_node(
                "Incident",
                title,
                description=title,
                incident_id=current_incident,
                source_file=source_file,
                evidence=title,
            )

        for raw_line in lines:
            line = clean_text(raw_line)
            if not line:
                continue

            heading = HEADING_RE.match(raw_line)
            if heading:
                level = len(heading.group(1))
                heading_text = clean_text(heading.group(2))
                if level == 2:
                    current_h2 = heading_text
                    current_solution = None
                if level <= 3:
                    current_service = self.service_from_text(heading_text) or current_service
                    current_api = self.first_api(heading_text) or (None if level <= 2 else current_api)
                    current_table = self.first_table(heading_text) or (None if level <= 2 else current_table)
                    current_error = self.first_error(heading_text) or (None if level <= 2 else current_error)
                if level == 3 and current_h2 == "修复动作":
                    current_solution = heading_text
                    self.add_node(
                        "Solution",
                        current_solution,
                        tool=SOLUTION_TO_TOOL.get(current_solution, ""),
                        source_file=source_file,
                        evidence=line,
                    )
                    if current_runbook:
                        self.add_relation("Runbook", current_runbook, "FIXED_BY", "Solution", current_solution, source_file, line)
                self.discover_nodes(line, source_file)
                continue

            self.discover_nodes(line, source_file)

            explicit_service = self.value_after_colon(line, "服务名称")
            if explicit_service:
                current_service = self.canonical_service(explicit_service)

            explicit_error = self.first_error(line)
            if explicit_error and line.startswith("含义"):
                current_error = explicit_error

            if current_service:
                self.handle_service_context(current_service, line, source_file)
            if current_api:
                self.handle_api_context(current_api, current_service, line, source_file)
            if current_table:
                self.handle_table_context(current_table, line, source_file)
            if current_error:
                self.handle_error_context(current_error, line, source_file)
            if current_runbook:
                self.handle_runbook_context(current_runbook, line, source_file)
            if current_solution:
                self.handle_solution_context(current_solution, line, source_file)
            if current_incident:
                self.handle_incident_context(title, line, source_file)

            self.handle_free_text_relations(line, source_file)

    def discover_nodes(self, line: str, source_file: str) -> None:
        for service in self.extract_services(line):
            self.add_node("Service", service, source_file=source_file, evidence=line)
        for api in self.extract_apis(line):
            self.add_node("API", api, source_file=source_file, evidence=line)
        for table in self.extract_tables(line):
            self.add_node("DatabaseTable", table, source_file=source_file, evidence=line)
        for error in self.extract_errors(line):
            self.add_node("ErrorCode", error, source_file=source_file, evidence=line)
        for team in self.extract_teams(line):
            self.add_node("Team", team, source_file=source_file, evidence=line)
        for solution, tool in SOLUTION_TO_TOOL.items():
            if solution in line or (tool and tool in line):
                self.add_node("Solution", solution, tool=tool, source_file=source_file, evidence=line)

    def handle_service_context(self, service: str, line: str, source_file: str) -> None:
        owner = self.value_after_colon(line, "服务负责人")
        if owner:
            team = normalize_team(owner)
            self.add_relation("Team", team, "OWNS", "Service", service, source_file, line)
            self.add_node("Service", service, owner=team, source_file=source_file, evidence=line)

        if "主要接口" in line:
            for api in self.extract_apis(line):
                self.add_relation("Service", service, "EXPOSES_API", "API", api, source_file, line)

        if "主要数据库表" in line:
            for table in self.extract_tables(line):
                self.add_relation("Service", service, "WRITES_TABLE", "DatabaseTable", table, source_file, line)

        if "依赖服务" in line:
            for dependency in self.extract_services(line):
                if dependency != service:
                    self.add_relation("Service", service, "DEPENDS_ON", "Service", dependency, source_file, line)

        if "常见错误码" in line:
            for error in self.extract_errors(line):
                self.add_relation("Service", service, "HAS_ERROR", "ErrorCode", error, source_file, line)

    def handle_api_context(
        self,
        api: str,
        current_service: Optional[str],
        line: str,
        source_file: str,
    ) -> None:
        if current_service:
            self.add_relation("Service", current_service, "EXPOSES_API", "API", api, source_file, line)

        if "写入表" in line:
            for table in self.extract_tables(line):
                self.add_relation("API", api, "WRITES_TABLE", "DatabaseTable", table, source_file, line)
                if current_service:
                    self.add_relation("Service", current_service, "WRITES_TABLE", "DatabaseTable", table, source_file, line)

        if "读取表" in line:
            for table in self.extract_tables(line):
                self.add_relation("API", api, "READS_TABLE", "DatabaseTable", table, source_file, line)
                if current_service:
                    self.add_relation("Service", current_service, "READS_TABLE", "DatabaseTable", table, source_file, line)

        if "错误码" in line:
            for error in self.extract_errors(line):
                self.add_relation("API", api, "HAS_ERROR", "ErrorCode", error, source_file, line)

        if "的 `/api/" in line or "的 /api/" in line:
            for downstream_api in self.extract_apis(line):
                if downstream_api != api:
                    self.add_relation("API", api, "CALLS_API", "API", downstream_api, source_file, line)
            for service in self.extract_services(line):
                if current_service and service != current_service:
                    self.add_relation("Service", current_service, "DEPENDS_ON", "Service", service, source_file, line)

    def handle_table_context(self, table: str, line: str, source_file: str) -> None:
        if "写入服务" in line or "更新服务" in line:
            for service in self.extract_services(line):
                self.add_relation("Service", service, "WRITES_TABLE", "DatabaseTable", table, source_file, line)

        if "关联接口" in line:
            for api in self.extract_apis(line):
                relation = "WRITES_TABLE" if table in {"payment_callback_log", "payment_order"} else "READS_TABLE"
                self.add_relation("API", api, relation, "DatabaseTable", table, source_file, line)

        if "关联错误码" in line:
            for error in self.extract_errors(line):
                self.add_relation("ErrorCode", error, "AFFECTS", "DatabaseTable", table, source_file, line)

    def handle_error_context(self, error: str, line: str, source_file: str) -> None:
        if "影响接口" in line or "可能影响接口" in line:
            for api in self.extract_apis(line):
                self.add_relation("ErrorCode", error, "AFFECTS", "API", api, source_file, line)

        if "影响表" in line or "可能影响表" in line:
            for table in self.extract_tables(line):
                self.add_relation("ErrorCode", error, "AFFECTS", "DatabaseTable", table, source_file, line)

        if "责任团队" in line:
            for team in self.extract_teams(line):
                self.add_relation("Team", team, "OWNS", "ErrorCode", error, source_file, line)

    def handle_runbook_context(self, runbook: str, line: str, source_file: str) -> None:
        for error in self.extract_errors(line):
            self.add_relation("ErrorCode", error, "HAS_RUNBOOK", "Runbook", runbook, source_file, line)

        for service in self.extract_services(line):
            if service in {"PaymentService", "OrderService"}:
                self.add_relation("Service", service, "HAS_RUNBOOK", "Runbook", runbook, source_file, line)

        for team in self.extract_teams(line):
            if "维护团队" in line or "值班团队" in line:
                self.add_relation("Team", team, "OWNS", "Runbook", runbook, source_file, line)

    def handle_solution_context(self, solution: str, line: str, source_file: str) -> None:
        if "工具" in line:
            tool = self.value_after_colon(line, "工具")
            self.add_node("Solution", solution, tool=tool, source_file=source_file, evidence=line)

        if "适用错误码" in line:
            for error in self.extract_errors(line):
                self.add_relation("ErrorCode", error, "FIXED_BY", "Solution", solution, source_file, line)

        if "负责人" in line:
            for team in self.extract_teams(line):
                self.add_relation("Team", team, "OWNS", "Solution", solution, source_file, line)

    def handle_incident_context(self, incident_name: str, line: str, source_file: str) -> None:
        if "责任团队" in line or "协同团队" in line:
            for team in self.extract_teams(line):
                self.add_relation("Team", team, "OWNS", "Incident", incident_name, source_file, line)

        if "影响服务" in line:
            for service in self.extract_services(line):
                self.add_relation("Incident", incident_name, "AFFECTS", "Service", service, source_file, line)
                self.add_relation("Service", service, "RELATED_TO_INCIDENT", "Incident", incident_name, source_file, line)

        if "影响接口" in line:
            for api in self.extract_apis(line):
                self.add_relation("Incident", incident_name, "AFFECTS", "API", api, source_file, line)
                self.add_relation("API", api, "RELATED_TO_INCIDENT", "Incident", incident_name, source_file, line)

        if "影响表" in line:
            for table in self.extract_tables(line):
                self.add_relation("Incident", incident_name, "AFFECTS", "DatabaseTable", table, source_file, line)
                self.add_relation("DatabaseTable", table, "RELATED_TO_INCIDENT", "Incident", incident_name, source_file, line)

        if "主要错误码" in line:
            for error in self.extract_errors(line):
                self.add_relation("ErrorCode", error, "RELATED_TO_INCIDENT", "Incident", incident_name, source_file, line)

        if "执行" in line:
            for solution, tool in SOLUTION_TO_TOOL.items():
                if solution in line or (tool and tool in line):
                    self.add_relation("Incident", incident_name, "FIXED_BY", "Solution", solution, source_file, line)

        if "线程池从 32 调整为 64" in line:
            self.add_relation("Incident", incident_name, "FIXED_BY", "Solution", "扩容 PaymentService 实例", source_file, line)

        if "队列削峰" in line:
            self.add_relation("Incident", incident_name, "FIXED_BY", "Solution", "增加队列削峰能力", source_file, line)

    def handle_free_text_relations(self, line: str, source_file: str) -> None:
        service_dependency = re.match(r"(OrderService|PaymentService|InventoryService|FulfillmentService)\s+依赖\s+(.+)", line)
        if service_dependency:
            source = service_dependency.group(1)
            for target in self.extract_services(service_dependency.group(2)):
                if target != source:
                    self.add_relation("Service", source, "DEPENDS_ON", "Service", target, source_file, line)

        if line.startswith("PaymentService") and "写入" in line:
            for table in self.extract_tables(line):
                self.add_relation("Service", "PaymentService", "WRITES_TABLE", "DatabaseTable", table, source_file, line)
            if "OrderService" in line:
                self.add_relation("Service", "PaymentService", "DEPENDS_ON", "Service", "OrderService", source_file, line)

        if line.startswith("InventoryService") and "写入" in line:
            for table in self.extract_tables(line):
                self.add_relation("Service", "InventoryService", "WRITES_TABLE", "DatabaseTable", table, source_file, line)

        if "/api/payment/callback" in line:
            for error in self.extract_errors(line):
                self.add_relation("API", "/api/payment/callback", "HAS_ERROR", "ErrorCode", error, source_file, line)
            if "写入" in line:
                for table in self.extract_tables(line):
                    self.add_relation("API", "/api/payment/callback", "WRITES_TABLE", "DatabaseTable", table, source_file, line)

        if "通知 OrderService" in line:
            self.add_relation("Service", "PaymentService", "DEPENDS_ON", "Service", "OrderService", source_file, line)

    def write_outputs(self, output_dir: Path) -> None:
        output_dir.mkdir(parents=True, exist_ok=True)
        self.write_nodes(output_dir / "nodes.csv")
        self.write_relationships(output_dir / "relationships.csv")
        self.write_import_cypher(output_dir / "import.cypher")
        self.write_validation_queries(output_dir / "validation_queries.cypher")
        self.write_summary(output_dir / "extraction_summary.json")

    def write_nodes(self, path: Path) -> None:
        fieldnames = [
            "node_id",
            "label",
            "name",
            "description",
            "owner",
            "domain",
            "incident_id",
            "tool",
            "source_files",
            "evidence",
        ]
        with path.open("w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=fieldnames)
            writer.writeheader()
            for node in sorted(self.nodes.values(), key=lambda n: (n.label, n.name)):
                writer.writerow(node.row())

    def write_relationships(self, path: Path) -> None:
        fieldnames = ["start_id", "end_id", "type", "source_file", "evidence"]
        with path.open("w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=fieldnames)
            writer.writeheader()
            for rel in sorted(self.relationships.values(), key=lambda r: (r.type, r.start_id, r.end_id)):
                writer.writerow(rel.row())

    def write_import_cypher(self, path: Path) -> None:
        labels = sorted({node.label for node in self.nodes.values()})
        rel_types = sorted({rel.type for rel in self.relationships.values()})

        lines = [
            """// Neo4j import script for the enterprise-document Graph RAG demo.
// Copy nodes.csv and relationships.csv into Neo4j import directory before running.

MATCH (n:Entity) DETACH DELETE n;

CREATE CONSTRAINT entity_node_id IF NOT EXISTS
FOR (n:Entity) REQUIRE n.node_id IS UNIQUE;
""",
        ]

        for label in labels:
            lines.append(
                f"""
LOAD CSV WITH HEADERS FROM 'file:///nodes.csv' AS row
WITH row WHERE row.label = '{label}'
MERGE (n:Entity:{label} {{node_id: row.node_id}})
SET n.name = row.name,
    n.description = row.description,
    n.owner = row.owner,
    n.domain = row.domain,
    n.incident_id = row.incident_id,
    n.tool = row.tool,
    n.source_files = split(coalesce(row.source_files, ''), ';'),
    n.evidence = row.evidence;
"""
            )

        for rel_type in rel_types:
            lines.append(
                f"""
LOAD CSV WITH HEADERS FROM 'file:///relationships.csv' AS row
WITH row WHERE row.type = '{rel_type}'
MATCH (start:Entity {{node_id: row.start_id}})
MATCH (end:Entity {{node_id: row.end_id}})
MERGE (start)-[r:{rel_type}]->(end)
SET r.source_file = row.source_file,
    r.evidence = row.evidence;
"""
            )

        lines.append(
            """
MATCH (n:Entity)
RETURN labels(n) AS labels, count(*) AS count
ORDER BY labels;

MATCH ()-[r]->()
RETURN type(r) AS relationship_type, count(*) AS count
ORDER BY relationship_type;
"""
        )

        path.write_text("".join(lines), encoding="utf-8")

    def write_validation_queries(self, path: Path) -> None:
        path.write_text(
            """// Validation queries for the demo graph.

// 1. Error impact range.
MATCH (e:ErrorCode {name: "PAYMENT_CALLBACK_TIMEOUT"})-[:AFFECTS]->(target)
RETURN labels(target) AS labels, target.name AS name;

// 2. Tables written by the payment callback API.
MATCH (api:API {name: "/api/payment/callback"})-[r:READS_TABLE|WRITES_TABLE]->(t:DatabaseTable)
RETURN type(r) AS relation, t.name AS table_name;

// 3. Solutions for the payment callback timeout error.
MATCH (e:ErrorCode {name: "PAYMENT_CALLBACK_TIMEOUT"})-[:FIXED_BY]->(s:Solution)
RETURN s.name AS solution, s.tool AS tool;

// 4. Service dependencies of OrderService.
MATCH (s:Service {name: "OrderService"})-[:DEPENDS_ON]->(dep:Service)
RETURN s.name AS service, collect(dep.name) AS dependencies;

// 5. Incident-related entities.
MATCH (n)-[:RELATED_TO_INCIDENT]->(i:Incident)
WHERE i.incident_id = "INC-20260412-001"
RETURN labels(n) AS labels, n.name AS name;
""",
            encoding="utf-8",
        )

    def write_summary(self, path: Path) -> None:
        label_counts: Dict[str, int] = {}
        relation_counts: Dict[str, int] = {}
        for node in self.nodes.values():
            label_counts[node.label] = label_counts.get(node.label, 0) + 1
        for rel in self.relationships.values():
            relation_counts[rel.type] = relation_counts.get(rel.type, 0) + 1

        summary = {
            "docs_dir": str(self.docs_dir),
            "node_count": len(self.nodes),
            "relationship_count": len(self.relationships),
            "node_labels": dict(sorted(label_counts.items())),
            "relationship_types": dict(sorted(relation_counts.items())),
        }
        path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    @staticmethod
    def document_title(lines: Iterable[str]) -> str:
        for line in lines:
            match = re.match(r"^#\s+(.+?)\s*$", line)
            if match:
                return clean_text(match.group(1))
        return ""

    @staticmethod
    def find_metadata(lines: Iterable[str], key: str) -> str:
        for line in lines:
            value = EnterpriseGraphExtractor.value_after_colon(clean_text(line), key)
            if value:
                return value
        return ""

    @staticmethod
    def value_after_colon(line: str, key: str) -> str:
        prefix = f"{key}："
        if prefix in line:
            return clean_text(line.split(prefix, 1)[1])
        return ""

    @staticmethod
    def first_match(pattern: re.Pattern[str], text: str) -> str:
        match = pattern.search(text)
        if not match:
            return ""
        return next(group for group in match.groups() if group) if match.groups() else match.group(0)

    @staticmethod
    def canonical_service(value: str) -> str:
        value = clean_text(value)
        return SERVICE_ALIASES.get(value, value)

    def service_from_text(self, text: str) -> str:
        for alias, service in SERVICE_ALIASES.items():
            if alias in text:
                return service
        services = self.extract_services(text)
        return services[0] if services else ""

    @staticmethod
    def extract_apis(text: str) -> List[str]:
        results = []
        for match in API_RE.findall(text):
            api = match[0] or match[1]
            if api not in results:
                results.append(api)
        return results

    @staticmethod
    def extract_tables(text: str) -> List[str]:
        results = []
        for table in TABLE_RE.findall(text):
            if table in KNOWN_TABLES and table not in results:
                results.append(table)
        return results

    @staticmethod
    def extract_errors(text: str) -> List[str]:
        results = []
        for match in ERROR_RE.findall(text):
            error = match[0] or match[1]
            if error not in results:
                results.append(error)
        return results

    @staticmethod
    def extract_services(text: str) -> List[str]:
        services = []
        for alias, service in SERVICE_ALIASES.items():
            if alias in text and service not in services:
                services.append(service)
        for service in SERVICE_RE.findall(text):
            if service in KNOWN_SERVICES and service not in services:
                services.append(service)
        return services

    @staticmethod
    def extract_teams(text: str) -> List[str]:
        teams = []
        for team in KNOWN_TEAMS:
            if team in text:
                normalized = normalize_team(team)
                if normalized not in teams:
                    teams.append(normalized)
        return teams

    @classmethod
    def first_api(cls, text: str) -> str:
        apis = cls.extract_apis(text)
        return apis[0] if apis else ""

    @classmethod
    def first_table(cls, text: str) -> str:
        tables = cls.extract_tables(text)
        return tables[0] if tables else ""

    @classmethod
    def first_error(cls, text: str) -> str:
        errors = cls.extract_errors(text)
        return errors[0] if errors else ""


def main() -> None:
    extractor = EnterpriseGraphExtractor(DOCS_DIR)
    extractor.extract()
    extractor.write_outputs(OUTPUT_DIR)
    summary = json.loads((OUTPUT_DIR / "extraction_summary.json").read_text(encoding="utf-8"))
    print(f"Generated graph artifacts in: {OUTPUT_DIR}")
    print(f"Nodes: {summary['node_count']}")
    print(f"Relationships: {summary['relationship_count']}")
    print("Node labels:", summary["node_labels"])
    print("Relationship types:", summary["relationship_types"])


if __name__ == "__main__":
    main()
