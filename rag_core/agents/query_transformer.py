"""Query Transformer — HyDE and multi-query expansion for improved vector retrieval.

HyDE (Hypothetical Document Embeddings):
  Generates a hypothetical document that would answer the query, then embeds
  that document instead of the raw query. Bridges the embedding asymmetry
  between questions and answers.

Multi-Query Expansion:
  Generates N alternative phrasings of the query to increase lexical/semantic
  coverage. Each variant retrieves independently, results merged via RRF.
"""

from __future__ import annotations

import json
import re
from typing import List

from rag_core.client import LLMClient


class QueryTransformer:
    """Transforms queries for improved vector retrieval."""

    def __init__(self, client: LLMClient):
        self.client = client

    def hyde(self, query: str, query_type: str = "general") -> str:
        """Generate a hypothetical document chunk that would answer this query.

        The hypothetical document is embedded instead of the raw query,
        bridging the embedding space gap between questions and answers.
        """
        prompt = f"""你是一个企业知识库文档。请写一段大约 300 字的文档片段，内容是回答以下问题的技术文档。
不要提及问题本身，直接写出文档内容。使用企业技术文档的风格，包含具体的服务名、接口名、表名等。

问题类型: {query_type}
问题: {query}

只输出文档片段内容，不要有其他文字。"""

        resp = self.client.chat(
            messages=[{"role": "user", "content": prompt}],
            temperature=0.3,
            max_tokens=500,
        )
        return resp["content"].strip()

    def multi_query(self, query: str, n: int = 2) -> List[str]:
        """Generate N alternative phrasings of the query for diverse retrieval.

        Each phrasing preserves the semantic intent but uses different keywords
        and sentence structures, increasing the chance of matching relevant chunks.
        """
        prompt = f"""请将以下问题改写为 {n} 个不同的表述方式，每个用一行输出。
要求:
- 保持语义完全相同
- 使用不同的关键词和句式
- 适合向量检索（包含关键实体名和操作动词）
- 不要编号，不要添加额外解释

原始问题: {query}"""

        resp = self.client.chat(
            messages=[{"role": "user", "content": prompt}],
            temperature=0.5,
            max_tokens=300,
        )

        alternatives = []
        for line in resp["content"].strip().splitlines():
            line = line.strip()
            # Remove numbering like "1. " or "- "
            line = re.sub(r"^[\d\.\-\*]+\s*", "", line).strip()
            if line and line != query:
                alternatives.append(line)

        return alternatives[:n]
