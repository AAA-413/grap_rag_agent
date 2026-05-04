"""Answer Agent — synthesizes final answer with Strict Grounding citations.

Output: citation JSON (claim → source → evidence triplet) + human-readable Markdown.
"""

from __future__ import annotations

from typing import Any, Dict, List

from rag_core.base_agent import BaseAgent
from rag_core.client import LLMClient


class AnswerAgent(BaseAgent):
    """Synthesizes answer from graph + vector evidence with mandatory citations."""

    def __init__(self, client: LLMClient, temperature: float = 0.3, max_tokens: int = 4096):
        super().__init__("answer", client, temperature, max_tokens)

    @property
    def system_prompt(self) -> str:
        return """你是一个企业知识库问答专家。根据提供的图数据库查询结果和向量检索结果，合成最终答案。

严格要求：
1. 答案中的每个事实性陈述，必须能在提供的检索结果中找到依据
2. 每个 key claim 必须标注来源：graph 或 vector
3. 如果检索结果中没有某条信息，必须写"知识库未覆盖此信息"，禁止从训练知识中补充
4. 不确定的信息必须用"可能""推测"等修饰词并标注不确定性
5. 禁止编造字段名、表名、接口名、工具名

输出格式 (JSON only):
{
  "answer_text": "Markdown 格式的完整答案，中文",
  "citations": [
    {
      "claim": "答案中的一句话（具体声称）",
      "source": "graph|vector",
      "evidence": "检索结果中的原文证据",
      "reference_id": "graph中的node_id/rel 或 vector中的chunk_id"
    }
  ],
  "unverified_claims": ["无法在检索结果中验证的声称（如有）"],
  "knowledge_gaps": ["知识库明确未覆盖的信息"]
}"""

    def _validate_output(self, output: Dict[str, Any]) -> bool:
        required = {"answer_text", "citations"}
        if not required.issubset(output.keys()):
            return False
        citations = output.get("citations", [])
        if not isinstance(citations, list):
            return False
        for c in citations:
            if not all(k in c for k in ("claim", "source", "evidence")):
                return False
        return True

    def build_input(
        self,
        question: str,
        graph_result: Dict[str, Any] | None,
        vector_result: Dict[str, Any] | None,
    ) -> str:
        """Construct the user message with all evidence."""
        parts = [f"用户问题：{question}\n"]

        if graph_result and not graph_result.get("error"):
            parts.append("【图数据库查询结果】")
            parts.append(_format_graph_result(graph_result))
            parts.append("")

        if vector_result and not vector_result.get("error"):
            parts.append("【向量检索结果】")
            parts.append(_format_vector_result(vector_result))
            parts.append("")

        parts.append("请基于以上检索结果，合成最终答案。如果某些信息检索结果中不存在，请明确标注。")
        return "\n".join(parts)

    def run_with_evidence(
        self,
        question: str,
        graph_result: Dict[str, Any] | None,
        vector_result: Dict[str, Any] | None,
    ) -> Dict[str, Any]:
        """Convenience method: build input from evidence then run."""
        user_msg = self.build_input(question, graph_result, vector_result)
        return self.run(user_msg)


def _format_graph_result(result: Dict[str, Any]) -> str:
    """Format graph result for Answer Agent consumption."""
    lines = []
    if result.get("rows"):
        cols = result.get("columns", [])
        lines.append(f"列: {', '.join(cols)}")
        for i, row in enumerate(result["rows"][:20], 1):
            lines.append(f"  行{i}: {row}")
    if result.get("raw"):
        raw = result["raw"]
        if len(raw) > 2000:
            raw = raw[:2000] + "..."
        lines.append(raw)
    return "\n".join(lines) if lines else "(无图查询结果)"


def _format_vector_result(result: Dict[str, Any]) -> str:
    """Format vector result for Answer Agent consumption."""
    chunks = result.get("chunks", [])
    if not chunks:
        return "(无向量检索结果)"
    lines = []
    for i, chunk in enumerate(chunks, 1):
        lines.append(
            f"  [{i}] source={chunk['metadata'].get('source_file', '?')}, "
            f"section={chunk['metadata'].get('section_title', '?')}, "
            f"distance={chunk.get('distance', 0):.4f}\n"
            f"      text: {chunk['text'][:500]}"
        )
    return "\n".join(lines)
