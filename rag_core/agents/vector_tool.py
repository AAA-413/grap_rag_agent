"""Vector Tool — queries Chroma vector DB for similar document chunks.

Supports optional HyDE (Hypothetical Document Embeddings) and multi-query
expansion with RRF fusion for improved retrieval quality.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from rag_core.base_agent import BaseAgent
from rag_core.client import LLMClient, ModelConfig

VECTOR_DIR = Path(__file__).resolve().parents[2] / "vector_db"
COLLECTION_NAME = "enterprise_docs"


class VectorTool(BaseAgent):
    """Non-LLM agent: embeds query then retrieves top-K chunks from Chroma.

    Supports enhanced retrieval modes:
    - HyDE: generate hypothetical document, embed that instead of query
    - Multi-query: generate alternative phrasings, retrieve with each, RRF merge
    - Both can be combined for maximum coverage.

    Note: overrides run() entirely, as this is a tool, not an LLM agent.
    """

    def __init__(self, embedding_config: ModelConfig | None = None,
                 qa_client: Optional[LLMClient] = None):
        super().__init__("vector_tool", None)  # type: ignore[arg-type]
        self._embedding_config = embedding_config
        self._qa_client = qa_client
        self._transformer = None

    @property
    def system_prompt(self) -> str:
        return ""

    def _get_transformer(self):
        """Lazy-init QueryTransformer (avoids circular import)."""
        if self._transformer is None and self._qa_client is not None:
            from rag_core.agents.query_transformer import QueryTransformer
            self._transformer = QueryTransformer(self._qa_client)
        return self._transformer

    def _retrieve_single(self, query: str, top_k: int) -> List[Dict[str, Any]]:
        """Retrieve top-K chunks for a single query string."""
        from chromadb import PersistentClient

        if not VECTOR_DIR.exists():
            return []

        client = PersistentClient(path=str(VECTOR_DIR))
        try:
            collection = client.get_collection(COLLECTION_NAME)
        except Exception:
            return []

        embedding = _embed_text_bailian(query)
        if not embedding:
            return []

        result = collection.query(
            query_embeddings=[embedding],
            n_results=top_k,
            include=["documents", "metadatas", "distances"],
        )

        chunks = []
        if result["ids"] and result["ids"][0]:
            for i, chunk_id in enumerate(result["ids"][0]):
                chunks.append({
                    "chunk_id": chunk_id,
                    "text": (result["documents"][0][i] if result["documents"] else "")[:900],
                    "metadata": result["metadatas"][0][i] if result["metadatas"] else {},
                    "distance": result["distances"][0][i] if result["distances"] else 0,
                })

        return chunks

    def run(  # type: ignore[override]
        self,
        query: str,
        top_k: int = 6,
        use_hyde: bool = False,
        use_multi_query: bool = False,
        query_type: str = "general",
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """Query Chroma for top-K similar chunks.

        Args:
            query: search query string.
            top_k: number of results to return.
            use_hyde: if True, generate hypothetical document for embedding.
            use_multi_query: if True, generate alternative phrasings and RRF merge.
            query_type: query type hint for HyDE (impact/solution/dependency/etc).
        """
        from chromadb import PersistentClient

        if not VECTOR_DIR.exists():
            return {"error": "Vector DB not found. Run build_vector_db.py first.", "chunks": []}

        transformer = self._get_transformer()
        queries = [query]

        # HyDE: add hypothetical document as an additional query
        if use_hyde and transformer:
            try:
                hyde_doc = transformer.hyde(query, query_type)
                if hyde_doc:
                    queries.append(hyde_doc)
            except Exception:
                pass  # HyDE failure is non-fatal, fall back to original query

        # Multi-query: add alternative phrasings
        if use_multi_query and transformer:
            try:
                alternatives = transformer.multi_query(query, n=2)
                queries.extend(alternatives)
            except Exception:
                pass  # Multi-query failure is non-fatal

        # Retrieve with each query
        all_results = []
        for q in queries:
            chunks = self._retrieve_single(q, top_k)
            if chunks:
                all_results.append(chunks)

        if not all_results:
            return {"chunks": [], "count": 0}

        # If multiple result lists, merge with RRF
        if len(all_results) > 1:
            from rag_core.retrieval.rrf import rrf_merge
            merged = rrf_merge(all_results, k=60, top_n=top_k)
            return {"chunks": merged, "count": len(merged), "queries_used": len(queries)}

        return {"chunks": all_results[0], "count": len(all_results[0])}


def _embed_text_bailian(text: str) -> List[float]:
    """Embed a single text using Bailian embedding API."""
    import urllib.error
    import urllib.request

    api_key = os.environ.get("BAILIAN_API_KEY", "")
    base_url = os.environ.get("BAILIAN_BASE_URL", "").rstrip("/")
    model = os.environ.get("BAILIAN_EMBEDDING_MODEL", "text-embedding-v4")

    if not api_key or not base_url:
        return []

    endpoint = base_url + "/embeddings"

    payload = {"model": model, "input": text}
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        endpoint,
        data=data,
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
    )

    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            body = response.read().decode("utf-8")
    except Exception:
        return []

    result = json.loads(body)
    return result["data"][0]["embedding"]
