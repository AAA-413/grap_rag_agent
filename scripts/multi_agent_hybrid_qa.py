"""
Multi-agent hybrid QA CLI.

Agents:
1. Query Planner Agent: decide graph/vector/hybrid strategy.
2. Cypher Agent: generate read-only Cypher for Neo4j.
3. Graph Tool: execute Cypher.
4. Vector Tool: retrieve document evidence from Chroma.
5. Answer Agent: synthesize final answer.
6. Verifier Agent: score grounding and risks.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List

from build_vector_db import COLLECTION_NAME, VECTOR_DIR, embed_texts, require_chromadb
from llm_graph_qa import (
    BailianChatClient,
    LLMConfig,
    SCHEMA_TEXT,
    extract_json_object,
    generate_cypher,
    run_cypher,
)


ROOT = Path(__file__).resolve().parents[1]


def plan_query(client: BailianChatClient, question: str) -> Dict[str, Any]:
    prompt = f"""
你是 Query Planner Agent。请为企业文档 Graph RAG 问答制定检索计划。

可用工具：
1. graph：Neo4j 图数据库，适合服务依赖、接口读写表、错误影响范围、故障修复关系。
2. vector：Chroma 向量数据库，适合查原始文档证据、流程步骤、FAQ、故障复盘细节。
3. hybrid：同时查询图数据库和向量数据库，适合排障、影响分析、跨文档综合问题。

Schema:
{SCHEMA_TEXT}

用户问题：
{question}

返回严格 JSON：
{{
  "query_type": "impact|solution|dependency|table_io|incident|owner|general",
  "strategy": "graph|vector|hybrid",
  "entities": ["..."],
  "graph_question": "用于生成 Cypher 的问题",
  "vector_query": "用于向量检索的查询",
  "reason": "为什么这样规划"
}}
"""
    content = client.chat([{"role": "user", "content": prompt}], temperature=0.0)
    parsed = extract_json_object(content)
    strategy = parsed.get("strategy", "hybrid")
    if strategy not in {"graph", "vector", "hybrid"}:
        parsed["strategy"] = "hybrid"
    parsed.setdefault("graph_question", question)
    parsed.setdefault("vector_query", question)
    parsed.setdefault("entities", [])
    parsed.setdefault("query_type", "general")
    parsed.setdefault("reason", "")
    return parsed


def query_vector_db(query: str, top_k: int = 6) -> List[Dict[str, Any]]:
    chromadb = require_chromadb()
    if not VECTOR_DIR.exists():
        raise RuntimeError("向量数据库不存在，请先运行：python rag/scripts/build_vector_db.py")
    client = chromadb.PersistentClient(path=str(VECTOR_DIR))
    collection = client.get_collection(COLLECTION_NAME)
    embedding = embed_texts([query])[0]
    result = collection.query(
        query_embeddings=[embedding],
        n_results=top_k,
        include=["documents", "metadatas", "distances"],
    )
    evidences: List[Dict[str, Any]] = []
    for doc, metadata, distance in zip(
        result["documents"][0],
        result["metadatas"][0],
        result["distances"][0],
    ):
        evidences.append(
            {
                "source_file": metadata.get("source_file", ""),
                "section_title": metadata.get("section_title", ""),
                "distance": round(float(distance), 4),
                "snippet": doc[:900],
            }
        )
    return evidences


def graph_expansion_queries(plan: Dict[str, Any], question: str) -> List[Dict[str, str]]:
    query_type = str(plan.get("query_type", ""))
    text = question + " " + json.dumps(plan, ensure_ascii=False)
    queries: List[Dict[str, str]] = []

    if query_type == "solution" or any(keyword in text for keyword in ["修复", "排查", "Runbook", "手册"]):
        if "支付回调" in text or "PAYMENT_CALLBACK" in text:
            queries.append(
                {
                    "name": "runbook_solutions",
                    "cypher": (
                        "MATCH (r:Runbook {name: '支付回调失败排查手册'})-[:FIXED_BY]->(s:Solution) "
                        "OPTIONAL MATCH (e:ErrorCode)-[:HAS_RUNBOOK]->(r) "
                        "RETURN r.name AS runbook, collect(DISTINCT e.name) AS related_errors, "
                        "s.name AS solution, s.tool AS tool"
                    ),
                }
            )
    return queries


def combine_graph_results(primary_cypher: str, primary_result: str, expansions: List[Dict[str, str]]) -> str:
    sections = []
    for expansion in expansions:
        result = run_cypher(expansion["cypher"])
        sections.append(
            f"补充图谱证据 - {expansion['name']}:\n"
            + (result or "(empty)")
        )
    if primary_cypher:
        sections.append("主图谱查询结果:\n" + (primary_result or "(empty)"))
    return "\n\n".join(sections)


def synthesize_answer(
    client: BailianChatClient,
    question: str,
    plan: Dict[str, Any],
    cypher: str,
    graph_result: str,
    evidences: List[Dict[str, Any]],
) -> str:
    prompt = f"""
你是 Answer Agent。请基于图数据库结果和向量数据库证据回答问题。

要求：
1. 只能基于 graph_result 和 evidences 回答，不要编造。
2. 先给结论，再给依据。
3. 对排障类问题，输出步骤。
4. 保留服务名、接口、表名、错误码、工具名。
5. 末尾列出引用来源文件。
6. 如果某个错误码或方案没有证据，只能说“当前知识库未覆盖”，不要给经验性建议。
7. 补充图谱证据也是图数据库结果。如果补充图谱证据有数据，不要因为主图谱查询结果为空就说图数据库没有关系。
8. Solution 和 tool 必须一一对应，禁止把一个工具套到多个 Solution 上。
   例如 graph_result 中如果出现“补偿订单状态, order-status-compensation-job”，答案必须保留这个工具名。
9. 最终答案面向业务用户，不要出现 Query Planner、Cypher、Graph Expansion Tool、Primary Cypher、graph_result、Vector evidences 等内部调试术语。
   可以使用“图谱关系显示”“文档证据显示”“当前知识库未覆盖”等产品化表达。
10. 禁止新增证据中没有出现的字段名、状态值和校验项。
    例如文档证据没有 `payment_callback_log.status = SUCCESS`，就不能写这个验证条件。
    如果只知道“检查 payment_callback_log 是否存在对应记录”，就按这个粒度表达。
11. graph_result 中出现的所有 solution/tool 对必须完整列出，不能遗漏。
    例如如果图谱结果同时包含“补偿订单状态, order-status-compensation-job”和“重放支付回调, payment-callback-replay-job”，答案必须同时写出两项。

用户问题：
{question}

Query Planner 输出：
{json.dumps(plan, ensure_ascii=False, indent=2)}

Cypher：
{cypher or "(not used)"}

Graph result：
{graph_result or "(empty)"}

Vector evidences：
{json.dumps(evidences, ensure_ascii=False, indent=2)}
"""
    return client.chat([{"role": "user", "content": prompt}], temperature=0.2).strip()


def verify_answer(
    client: BailianChatClient,
    question: str,
    plan: Dict[str, Any],
    graph_result: str,
    evidences: List[Dict[str, Any]],
    answer: str,
) -> Dict[str, Any]:
    prompt = f"""
你是 QA Verifier Agent。请判断答案是否被图谱结果和文档证据支持。

返回严格 JSON：
{{
  "score": 0.0 到 1.0,
  "hit_entities": ["答案命中的关键实体"],
  "missing_or_weak_points": ["缺失或证据不足的点"],
  "risk": "low|medium|high",
  "comment": "一句话说明"
}}

评分规则：
- 如果答案包含 graph_result 和 evidences 中没有的修复建议、根因、配置项，risk 至少为 medium。
- 如果答案明确说明“当前知识库未覆盖”，且没有继续编造，不能因为缺少外部经验而扣太多分。
- 如果答案把 Solution 和 tool 的映射说错，score 最高为 0.6，risk 至少为 medium。
- 如果答案新增了 graph_result/evidences 中不存在的表字段、状态值、配置项或验证条件，score 最高为 0.75，risk 至少为 medium。
- 如果 graph_result 中出现的 Solution/tool 对在答案中被遗漏，score 最高为 0.75，risk 至少为 medium。

用户问题：
{question}

计划：
{json.dumps(plan, ensure_ascii=False)}

图谱结果：
{graph_result or "(empty)"}

文档证据：
{json.dumps(evidences, ensure_ascii=False)}

答案：
{answer}
"""
    content = client.chat([{"role": "user", "content": prompt}], temperature=0.0)
    return extract_json_object(content)


def run_hybrid_qa(question: str, debug: bool = False) -> None:
    config = LLMConfig.from_env()
    client = BailianChatClient(config)

    plan = plan_query(client, question)

    cypher = ""
    graph_result = ""
    if plan["strategy"] in {"graph", "hybrid"}:
        cypher_info = generate_cypher(client, plan.get("graph_question") or question)
        cypher = cypher_info["cypher"]
        primary_result = run_cypher(cypher)
        graph_result = combine_graph_results(cypher, primary_result, graph_expansion_queries(plan, question))

    evidences: List[Dict[str, Any]] = []
    if plan["strategy"] in {"vector", "hybrid"}:
        evidences = query_vector_db(plan.get("vector_query") or question)

    answer = synthesize_answer(client, question, plan, cypher, graph_result, evidences)
    verification = verify_answer(client, question, plan, graph_result, evidences, answer)

    print("\n问题：")
    print(question)

    print("\n回答：")
    print(answer)

    print("\n验证摘要：")
    print(f"score={verification.get('score')} risk={verification.get('risk')}")
    if verification.get("comment"):
        print(verification["comment"])

    if debug:
        print("\n--- Agent Debug Trace ---")
        print("\nQuery Planner Agent：")
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        print("\nCypher Agent：")
        print(cypher or "(not used)")
        print("\nGraph Tool：")
        print(graph_result or "(empty)")
        print("\nVector Tool：")
        print(json.dumps(evidences, ensure_ascii=False, indent=2))
        print("\nQA Verifier Agent：")
        print(json.dumps(verification, ensure_ascii=False, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description="Multi-agent hybrid Graph + Vector QA CLI")
    parser.add_argument("question", nargs="*", help="用户问题")
    parser.add_argument("--debug", action="store_true", help="显示完整 Agent trace、Cypher、图谱结果和向量证据")
    parser.add_argument("--show-details", action="store_true", help="兼容旧参数，等同于 --debug")
    args = parser.parse_args()

    question = " ".join(args.question).strip()
    if not question:
        question = input("请输入问题：").strip()
    if not question:
        print("问题不能为空")
        sys.exit(1)

    try:
        run_hybrid_qa(question, debug=args.debug or args.show_details)
    except Exception as exc:
        print(f"运行失败：{exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
