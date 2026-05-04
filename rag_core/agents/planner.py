"""Query Planner Agent — decides strategy, query type, and rewrites questions."""

from __future__ import annotations

import json
from typing import Any, Dict, List

from rag_core.base_agent import BaseAgent
from rag_core.client import LLMClient
from rag_core.kg.schema import SCHEMA_TEXT


class PlannerAgent(BaseAgent):
    """Decides graph/vector/hybrid strategy, identifies query type and entities.

    Output: {"strategy": "graph|vector|hybrid", "query_type": "...",
             "entities": [...], "graph_query": "...", "vector_query": "..."}
    """

    def __init__(self, client: LLMClient, temperature: float = 0.1, max_tokens: int = 2048):
        super().__init__("planner", client, temperature, max_tokens)

    @property
    def system_prompt(self) -> str:
        return f"""你是一个查询规划专家。分析用户问题，决定检索策略并改写查询。

{SCHEMA_TEXT}

策略选择规则：
- graph: 问题涉及实体间关系（依赖、影响、归属、关联故障等）
- vector: 问题涉及操作步骤、配置说明、FAQ 等长文本
- hybrid: 问题同时需要关系查询和文本上下文（如故障排查）

查询类型：
impact: 错误码/故障影响范围
solution: 故障修复方案/排查步骤
dependency: 服务/接口依赖关系
table_io: 接口读写哪些表
incident: 历史故障关联
owner: 归属/负责人
general: 通用查询

输出格式 (JSON only):
{{"strategy": "graph|vector|hybrid", "query_type": "impact|solution|dependency|table_io|incident|owner|general", "entities": ["实体列表"], "graph_query": "改写为适合 Cypher 的自然语言（精确使用已知实体名）", "vector_query": "改写为适合向量检索的自然语言（保留关键术语）", "reasoning": "规划依据"}}"""

    def _validate_output(self, output: Dict[str, Any]) -> bool:
        required = {"strategy", "query_type", "entities", "graph_query", "vector_query"}
        return required.issubset(output.keys()) and output["strategy"] in ("graph", "vector", "hybrid")


class RevisionPlanner(BaseAgent):
    """Planner for self-correcting round 2+: outputs structured revision_plan."""

    def __init__(self, client: LLMClient, temperature: float = 0.1, max_tokens: int = 2048):
        super().__init__("revision_planner", client, temperature, max_tokens)

    @property
    def system_prompt(self) -> str:
        return f"""你是一个查询修正规划专家。根据上一轮的 Verifier 反馈，制定精确的修正计划。

{SCHEMA_TEXT}

输出格式 (JSON only):
{{"revision_plan": [
  {{"agent": "cypher|vector|answer", "action": "expand_query|fix_field|add_missing|remove_hallucination", "target": "具体修正目标", "detail": "详细说明"}}
], "round_strategy": "graph|vector|hybrid", "expected_improvement": "预期本轮修正后改进了什么"}}

action 类型：
- expand_query: 补充查询遗漏的关系路径
- fix_field: 修正答案中错误的字段名/实体名
- add_missing: 补充遗漏的信息
- remove_hallucination: 删除捏造的信息"""

    def _validate_output(self, output: Dict[str, Any]) -> bool:
        plan = output.get("revision_plan")
        if not isinstance(plan, list) or len(plan) == 0:
            return False
        for item in plan:
            if not all(k in item for k in ("agent", "action", "target")):
                return False
        return True
