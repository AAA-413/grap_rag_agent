"""Cypher Agent — generates read-only Cypher queries with safety validation."""

from __future__ import annotations

import re
from typing import Any, Dict

from rag_core.base_agent import BaseAgent
from rag_core.client import LLMClient
from rag_core.kg.schema import (
    FORBIDDEN_CYPHER,
    NODE_LABELS,
    RELATIONSHIP_TYPES,
    SCHEMA_TEXT,
)


def validate_cypher(cypher: str) -> str:
    """Validate Cypher: blacklist check + whitelist check.

    Blacklist: forbidden write-keywords
    Whitelist: all node labels and relationship types must be in schema
    """
    cypher = cypher.strip().rstrip(";")
    if not cypher:
        raise ValueError("Cypher 为空")

    upper = re.sub(r"\s+", " ", cypher.upper())

    # Blacklist
    for token in FORBIDDEN_CYPHER:
        if re.search(rf"\b{re.escape(token)}\b", upper):
            raise ValueError(f"拒绝执行非只读 Cypher：包含 {token}")

    # Must have RETURN and MATCH
    if not re.search(r"\bRETURN\b", upper):
        raise ValueError("Cypher 必须包含 RETURN")
    if not re.search(r"\bMATCH\b|\bOPTIONAL MATCH\b", upper):
        raise ValueError("Cypher 必须包含 MATCH 或 OPTIONAL MATCH")

    # Whitelist: extract labels used (like :Label after MATCH/WHERE/RETURN, NOT inside [...])
    # Labels appear as :LabelName in contexts like (n:Label), WHERE n:Label, etc.
    # But NOT inside relationship patterns like [:REL_TYPE] or [r:REL_TYPE]
    # Strip relationship brackets before extracting labels
    cypher_no_rels = re.sub(r"\[[^\]]*\]", "", cypher)
    used_labels = set(re.findall(r":(\w+)", cypher_no_rels))
    valid_labels = set(NODE_LABELS.keys()) | {"Entity"}
    unknown_labels = used_labels - valid_labels
    if unknown_labels:
        raise ValueError(f"Cypher 使用了未知标签: {unknown_labels}。允许的标签: {valid_labels}")

    # Whitelist: extract relationship types from inside [...] patterns
    # Match patterns like [:REL_TYPE], [r:REL_TYPE*n..m], [r:REL_TYPE|ALT]
    rel_patterns = re.findall(r"\[[^\]]*:([A-Z_][A-Z_0-9]*)", cypher, flags=re.ASCII)
    used_rels = set(rel_patterns)
    unknown_rels = used_rels - set(RELATIONSHIP_TYPES.keys())
    if unknown_rels:
        raise ValueError(f"Cypher 使用了未知关系类型: {unknown_rels}。允许的类型: {list(RELATIONSHIP_TYPES.keys())}")

    return cypher


class CypherAgent(BaseAgent):
    """Generates read-only Cypher from a natural language graph query."""

    def __init__(self, client: LLMClient, temperature: float = 0.0, max_tokens: int = 2048):
        super().__init__("cypher", client, temperature, max_tokens)

    @property
    def system_prompt(self) -> str:
        labels = list(NODE_LABELS.keys())
        return f"""你是一个 Neo4j Cypher 查询专家。将用户的图查询需求转换为只读 Cypher 语句。

{SCHEMA_TEXT}

严格规则：
1. 只使用 SCHEMA 中列出的节点标签: {labels}。禁止发明新标签（如 Event、Interface、Field 等都不存在）
2. 只生成 MATCH ... RETURN 语句，禁止 CREATE/DELETE/SET/MERGE/DROP
3. 使用 OPTIONAL MATCH 处理可选路径
4. 用 COLLECT(DISTINCT ...) 聚合多值字段
5. 对可能返回大量结果的查询加 LIMIT 20
6. 返回节点属性用 n.name, n.description
7. 关系方向必须与 Schema 定义一致
8. 实体名必须精确匹配，如 ErrorCode 的 name 是 \"PAYMENT_CALLBACK_TIMEOUT\"，不是 \"PAYMENT_CALLBACK\" 等缩写

输出格式 (JSON only):
{{"cypher": "MATCH ... RETURN ...", "explanation": "查询意图的中文解释（一句话）"}}

再次强调：只使用 {labels} 这几个节点标签，不要发明任何新的标签名！"""

    def _validate_output(self, output: Dict[str, Any]) -> bool:
        cypher = output.get("cypher", "")
        if not cypher:
            return False
        try:
            validate_cypher(cypher)
            return True
        except ValueError:
            return False
