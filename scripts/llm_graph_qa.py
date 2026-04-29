"""
LLM-powered Graph RAG question answering demo.

This script connects a Bailian/OpenAI-compatible chat model with the local
Neo4j graph. The model is used as two agents:
1. Cypher Agent: translate a natural-language question into a safe Cypher query.
2. Answer Agent: explain the graph query result in Chinese with evidence.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import textwrap
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List


ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = ROOT / ".env"
GRAPH_OUTPUT = ROOT / "graph_output"

FORBIDDEN_CYPHER = {
    "CREATE",
    "MERGE",
    "DELETE",
    "DETACH",
    "SET",
    "REMOVE",
    "DROP",
    "LOAD",
    "CALL",
    "CREATE CONSTRAINT",
    "CREATE INDEX",
}

SCHEMA_TEXT = """
Node labels:
- Service(name, owner, description, source_files, evidence)
- API(name, description, source_files, evidence)
- DatabaseTable(name, description, source_files, evidence)
- ErrorCode(name, description, source_files, evidence)
- Runbook(name, description, source_files, evidence)
- Incident(name, incident_id, description, source_files, evidence)
- Solution(name, tool, description, source_files, evidence)
- Team(name, responsibility, source_files, evidence)

Relationship types:
- OWNS: Team -> Service/ErrorCode/Runbook/Solution/Incident
- EXPOSES_API: Service -> API
- DEPENDS_ON: Service -> Service
- CALLS_API: API -> API
- READS_TABLE: Service/API -> DatabaseTable
- WRITES_TABLE: Service/API -> DatabaseTable
- HAS_ERROR: Service/API -> ErrorCode
- AFFECTS: ErrorCode/Incident -> Service/API/DatabaseTable
- HAS_RUNBOOK: Service/ErrorCode -> Runbook
- FIXED_BY: ErrorCode/Incident/Runbook -> Solution
- RELATED_TO_INCIDENT: Service/API/DatabaseTable/ErrorCode -> Incident

Important entities:
- Services: OrderService, PaymentService, InventoryService, FulfillmentService
- APIs: /api/order/create, /api/order/status, /api/payment/create, /api/payment/callback
- Tables: order_main, order_status_history, payment_order, payment_callback_log, inventory_reservation
- Error codes: PAYMENT_CALLBACK_TIMEOUT, PAYMENT_SIGNATURE_INVALID, INVENTORY_RESERVE_FAILED
- Runbook: 支付回调失败排查手册
- Incident id: INC-20260412-001
"""


def load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


@dataclass
class LLMConfig:
    api_key: str
    base_url: str
    model: str

    @classmethod
    def from_env(cls) -> "LLMConfig":
        load_dotenv(ENV_PATH)
        missing = [
            name
            for name in ("BAILIAN_API_KEY", "BAILIAN_BASE_URL", "BAILIAN_MODEL")
            if not os.getenv(name) or os.getenv(name, "").startswith("your_")
        ]
        if missing:
            raise RuntimeError(
                "缺少百炼配置："
                + ", ".join(missing)
                + f"\n请复制 {ROOT / '.env.example'} 为 {ENV_PATH}，填入你的 URL、API Key 和模型名。"
            )
        return cls(
            api_key=os.environ["BAILIAN_API_KEY"],
            base_url=os.environ["BAILIAN_BASE_URL"].rstrip("/"),
            model=os.environ["BAILIAN_MODEL"],
        )


class BailianChatClient:
    def __init__(self, config: LLMConfig) -> None:
        self.config = config

    def chat(self, messages: List[Dict[str, str]], temperature: float = 0.1) -> str:
        endpoint = self.config.base_url
        if not endpoint.endswith("/chat/completions"):
            endpoint = endpoint + "/chat/completions"

        payload = {
            "model": self.config.model,
            "messages": messages,
            "temperature": temperature,
        }
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            endpoint,
            data=data,
            method="POST",
            headers={
                "Authorization": f"Bearer {self.config.api_key}",
                "Content-Type": "application/json",
            },
        )

        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                body = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            error_body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"LLM HTTP {exc.code}: {error_body}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"LLM request failed: {exc}") from exc

        result = json.loads(body)
        return result["choices"][0]["message"]["content"]


def extract_json_object(text: str) -> Dict[str, Any]:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?", "", text, flags=re.IGNORECASE).strip()
        text = re.sub(r"```$", "", text).strip()
    match = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if not match:
        raise ValueError(f"模型没有返回 JSON 对象：{text}")
    return json.loads(match.group(0))


def validate_cypher(cypher: str) -> str:
    cypher = cypher.strip().rstrip(";")
    if not cypher:
        raise ValueError("Cypher 为空")
    upper = re.sub(r"\s+", " ", cypher.upper())
    for token in FORBIDDEN_CYPHER:
        if re.search(rf"\b{re.escape(token)}\b", upper):
            raise ValueError(f"拒绝执行非只读 Cypher：包含 {token}")
    if not re.search(r"\bRETURN\b", upper):
        raise ValueError("Cypher 必须包含 RETURN")
    if not re.search(r"\bMATCH\b|\bOPTIONAL MATCH\b", upper):
        raise ValueError("Cypher 必须包含 MATCH 或 OPTIONAL MATCH")
    return cypher


def run_cypher(cypher: str) -> str:
    user = os.getenv("NEO4J_USER", "neo4j")
    password = os.getenv("NEO4J_PASSWORD", "enterpriseRag2026")
    command = [
        "docker",
        "compose",
        "exec",
        "-T",
        "neo4j",
        "cypher-shell",
        "-u",
        user,
        "-p",
        password,
        cypher,
    ]
    completed = subprocess.run(
        command,
        cwd=ROOT,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if completed.returncode != 0:
        raise RuntimeError(
            "Cypher 执行失败：\n"
            + completed.stderr.strip()
            + "\n请确认 Neo4j 已启动，并已执行 import_neo4j.ps1。"
        )
    return completed.stdout.strip()


def generate_cypher(client: BailianChatClient, question: str) -> Dict[str, str]:
    prompt = f"""
你是企业知识图谱 Cypher Agent。请根据用户问题生成一个只读 Neo4j Cypher 查询。

必须遵守：
1. 只能使用 MATCH / OPTIONAL MATCH / WHERE / WITH / RETURN / ORDER BY / LIMIT。
2. 禁止 CREATE、MERGE、SET、DELETE、LOAD CSV、CALL、DROP、REMOVE。
3. 只能使用给定 Schema 中的节点标签、关系类型和属性。
4. 优先查询图谱关系，不要编造不存在的实体。
5. 所有节点都有通用标签 Entity，同时还有业务标签。不要用 labels(n)[0] 判断业务类型；
   如需输出类型，请使用 CASE WHEN n:API THEN 'API' WHEN n:DatabaseTable THEN 'DatabaseTable' END。
6. 当用户问“支付回调失败怎么修复/怎么排查”这类宽泛排障问题时，应优先查询
   (:Runbook {{name: "支付回调失败排查手册"}})-[:FIXED_BY]->(:Solution)，并可同时查询关联 ErrorCode。
   不要只查询 PAYMENT_CALLBACK_TIMEOUT 直连的单个 Solution。
7. 关系方向必须符合 Schema。特别注意：
   - HAS_ERROR 是 (:Service|:API)-[:HAS_ERROR]->(:ErrorCode)，不是 ErrorCode 指向 API。
   - HAS_RUNBOOK 是 (:Service|:ErrorCode)-[:HAS_RUNBOOK]->(:Runbook)。
   - FIXED_BY 是 (:ErrorCode|:Incident|:Runbook)-[:FIXED_BY]->(:Solution)。
   如果方向不确定，可以用无方向关系 -[:RELATION]-，避免查空。
8. 返回严格 JSON，不要包含 Markdown。

示例：
问题：支付回调失败应该怎么修复？
推荐 Cypher：
MATCH (r:Runbook {{name: '支付回调失败排查手册'}})-[:FIXED_BY]->(s:Solution)
OPTIONAL MATCH (e:ErrorCode)-[:HAS_RUNBOOK]->(r)
RETURN r.name AS runbook, collect(DISTINCT e.name) AS related_errors, s.name AS solution, s.tool AS tool

如果问题同时提到错误码和 Runbook，仍然要优先保留 Runbook -> FIXED_BY -> Solution 的路径，
因为排障手册可能包含比错误码直连更多的修复动作。

Schema:
{SCHEMA_TEXT}

用户问题：
{question}

返回 JSON 格式：
{{
  "cypher": "MATCH ... RETURN ...",
  "intent": "说明查询意图",
  "expected_answer_type": "impact|solution|dependency|table_io|incident|owner|general"
}}
"""
    content = client.chat([{"role": "user", "content": prompt}], temperature=0.0)
    parsed = extract_json_object(content)
    cypher = validate_cypher(str(parsed.get("cypher", "")))
    return {
        "cypher": cypher,
        "intent": str(parsed.get("intent", "")),
        "expected_answer_type": str(parsed.get("expected_answer_type", "general")),
    }


def generate_answer(
    client: BailianChatClient,
    question: str,
    cypher_info: Dict[str, str],
    graph_result: str,
) -> str:
    prompt = f"""
你是企业文档知识图谱问答 Agent。请只基于图谱查询结果回答问题。

回答要求：
1. 用中文回答。
2. 先给结论，再给依据。
3. 如果结果为空，说明当前图谱没有找到依据，不要编造。
4. 保留关键实体名、接口名、表名、错误码和工具名。
5. 对排障类问题，输出可执行步骤。

用户问题：
{question}

查询意图：
{cypher_info["intent"]}

Cypher：
{cypher_info["cypher"]}

图谱查询结果：
{graph_result or "(empty)"}
"""
    return client.chat([{"role": "user", "content": prompt}], temperature=0.2).strip()


def ensure_graph_files_exist() -> None:
    required = [
        GRAPH_OUTPUT / "nodes.csv",
        GRAPH_OUTPUT / "relationships.csv",
        GRAPH_OUTPUT / "import.cypher",
    ]
    missing = [path for path in required if not path.exists()]
    if missing:
        raise RuntimeError("缺少图谱文件，请先运行 python rag/scripts/extract_graph.py")


def ask(question: str, show_cypher: bool = False) -> None:
    ensure_graph_files_exist()
    config = LLMConfig.from_env()
    client = BailianChatClient(config)
    cypher_info = generate_cypher(client, question)
    graph_result = run_cypher(cypher_info["cypher"])
    answer = generate_answer(client, question, cypher_info, graph_result)

    print("\n问题：")
    print(question)
    if show_cypher:
        print("\nCypher：")
        print(cypher_info["cypher"])
        print("\n图谱结果：")
        print(graph_result)
    print("\n回答：")
    print(answer)


def main() -> None:
    parser = argparse.ArgumentParser(description="LLM-powered Graph RAG QA demo")
    parser.add_argument("question", nargs="*", help="用户问题")
    parser.add_argument("--show-cypher", action="store_true", help="显示生成的 Cypher 和图谱结果")
    args = parser.parse_args()

    question = " ".join(args.question).strip()
    if not question:
        question = input("请输入问题：").strip()
    if not question:
        print("问题不能为空")
        sys.exit(1)

    try:
        ask(question, show_cypher=args.show_cypher)
    except Exception as exc:
        print(f"运行失败：{exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
