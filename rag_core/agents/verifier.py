"""Verifier Agent — fact-checks answers with claims_check + issues_summary.

Granularity C: receives full intermediate results (graph, vector, planner output, cypher),
outputs claims_check (refuted/confirmed/unverifiable) + issues_summary + corrective_hint.
Round 2+ includes round_comparison.
"""

from __future__ import annotations

from typing import Any, Dict, List

from rag_core.base_agent import BaseAgent
from rag_core.client import LLMClient


class VerifierAgent(BaseAgent):
    """Fact-checks synthesized answers against raw retrieval results."""

    def __init__(self, client: LLMClient, temperature: float = 0.0, max_tokens: int = 4096):
        super().__init__("verifier", client, temperature, max_tokens)

    @property
    def system_prompt(self) -> str:
        return """你是一个严格的知识问答事实核查专家。你会收到以下完整信息：
- 用户原始问题
- 查询规划器的策略和意图
- Cypher 查询语句
- 图数据库查询结果
- 向量检索结果
- Answer Agent 合成的答案

你的任务：逐条核查答案中每个事实性声称是否能在原始检索结果中找到依据。

核查规则：
1. 对于答案中的每个事实声称（字段名、实体名、关系、工具名、数值），标记为 refuted / confirmed / unverifiable
2. refuted：检索结果中有明确矛盾或该字段/关系在 Schema 中不存在
3. confirmed：检索结果中有明确证据支持
4. unverifiable：检索结果中没有涉及此信息，但也不矛盾
5. 所有判断必须引用具体 evidence 来源

输出格式 (JSON only):
{
  "score": 0.0-1.0 分数,
  "risk": "low|medium|high",
  "claims_check": [
    {
      "claim": "答案中的具体声称",
      "verdict": "refuted|confirmed|unverifiable",
      "source": "graph|vector|null",
      "correct_value": "正确的值（仅 refuted 时填写）",
      "severity": "high|medium|low",
      "location": "answer.字段映射|answer.修复步骤|answer.影响范围"
    }
  ],
  "issues_summary": [
    {"type": "hallucination|missing_relation|unverifiable_claim", "count": N, "severity": "high|medium|low"}
  ],
  "missing_from_answer": ["检索结果中有但答案遗漏的信息"],
  "corrective_hint": "给下一轮修正的具体建议（中文，精确到字段名/关系名）",
  "round_comparison": null
}

注意：round_comparison 在第一轮使用 null。第二轮才需要填写。"""

    def _validate_output(self, output: Dict[str, Any]) -> bool:
        required = {"score", "risk", "claims_check", "corrective_hint"}
        if not required.issubset(output.keys()):
            return False
        if not isinstance(output.get("claims_check"), list):
            return False
        return True

    def build_input(
        self,
        question: str,
        planner_output: Dict[str, Any] | None,
        cypher: str,
        graph_result: Dict[str, Any] | None,
        vector_result: Dict[str, Any] | None,
        answer_output: Dict[str, Any],
        previous_verifier_output: Dict[str, Any] | None = None,
    ) -> str:
        """Construct full verification input including all intermediate traces."""
        parts = [f"【用户问题】\n{question}\n"]

        if planner_output:
            parts.append(f"【Planner 规划】\n策略: {planner_output.get('strategy')}, "
                         f"类型: {planner_output.get('query_type')}, "
                         f"实体: {planner_output.get('entities')}")

        parts.append(f"【Cypher 查询】\n{cypher}\n")

        if graph_result:
            parts.append(f"【图查询结果】\n{_summarize_graph(graph_result)}\n")

        if vector_result:
            parts.append(f"【向量检索结果】\n{_summarize_vector(vector_result)}\n")

        parts.append(f"【Answer Agent 答案】\n{answer_output.get('answer_text', '')}\n")

        citations = answer_output.get("citations", [])
        if citations:
            parts.append(f"【Answer 引用来源】\n{citations}\n")

        if previous_verifier_output and previous_verifier_output.get("claims_check"):
            parts.append(f"【上一轮 Verifier 报告】\n")
            parts.append(f"Score: {previous_verifier_output.get('score')}")
            parts.append(f"Issues: {previous_verifier_output.get('issues_summary')}")
            parts.append(f"Corrective hint: {previous_verifier_output.get('corrective_hint')}")

        return "\n".join(parts)

    def run_verification(
        self,
        question: str,
        planner_output: Dict[str, Any] | None,
        cypher: str,
        graph_result: Dict[str, Any] | None,
        vector_result: Dict[str, Any] | None,
        answer_output: Dict[str, Any],
        previous_verifier: Dict[str, Any] | None = None,
    ) -> Dict[str, Any]:
        """Full verification: build input, run, enrich with round_comparison."""
        user_msg = self.build_input(
            question, planner_output, cypher,
            graph_result, vector_result, answer_output,
            previous_verifier,
        )
        result = self.run(user_msg)

        if previous_verifier:
            prev_score = previous_verifier.get("score", 0)
            curr_score = result.get("score", 0)
            prev_issues = set()
            for iss in previous_verifier.get("issues_summary", []):
                prev_issues.add(iss.get("type", ""))
            curr_issues = set()
            for iss in result.get("issues_summary", []):
                curr_issues.add(iss.get("type", ""))
            result["round_comparison"] = {
                "previous_score": prev_score,
                "delta": round(curr_score - prev_score, 2),
                "issues_resolved": list(prev_issues - curr_issues),
                "issues_remaining": list(prev_issues & curr_issues),
                "new_issues": list(curr_issues - prev_issues),
            }

        return result


def _summarize_graph(result: Dict[str, Any]) -> str:
    if result.get("error"):
        return f"Error: {result['error']}"
    rows = result.get("rows", [])
    if not rows:
        return str(result.get("raw", "(空)"))[:1000]
    return str(rows[:20])[:2000]


def _summarize_vector(result: Dict[str, Any]) -> str:
    if result.get("error"):
        return f"Error: {result['error']}"
    chunks = result.get("chunks", [])
    lines = []
    for c in chunks[:6]:
        lines.append(
            f"[{c.get('chunk_id')}] {c['metadata'].get('source_file','?')} | "
            f"{c['text'][:200]} | dist={c.get('distance',0):.4f}"
        )
    return "\n".join(lines)
