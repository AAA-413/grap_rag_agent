"""
Build a local Chroma vector database for enterprise documents.

Embeddings are generated through Bailian's OpenAI-compatible embeddings API.
The vector database stores Markdown chunks with source metadata so the hybrid
QA agent can combine graph facts with original document evidence.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List

from llm_graph_qa import ENV_PATH, LLMConfig, load_dotenv


ROOT = Path(__file__).resolve().parents[1]
DOCS_DIR = ROOT / "enterprise_docs"
VECTOR_DIR = ROOT / "vector_db"
COLLECTION_NAME = "enterprise_docs"


@dataclass
class Chunk:
    chunk_id: str
    text: str
    metadata: Dict[str, str]


def require_chromadb():
    try:
        import chromadb

        return chromadb
    except Exception as exc:
        raise RuntimeError(
            "缺少 chromadb。请先运行：python -m pip install -r rag/requirements.txt"
        ) from exc


def embedding_model() -> str:
    load_dotenv(ENV_PATH)
    return os.getenv("BAILIAN_EMBEDDING_MODEL", "text-embedding-v4")


def embed_texts(texts: List[str], batch_size: int = 8) -> List[List[float]]:
    config = LLMConfig.from_env()
    model = embedding_model()
    endpoint = config.base_url.rstrip("/")
    if not endpoint.endswith("/embeddings"):
        endpoint = endpoint + "/embeddings"

    embeddings: List[List[float]] = []
    for start in range(0, len(texts), batch_size):
        batch = texts[start : start + batch_size]
        payload = {"model": model, "input": batch}
        request = urllib.request.Request(
            endpoint,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            method="POST",
            headers={
                "Authorization": f"Bearer {config.api_key}",
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Embedding HTTP {exc.code}: {body}") from exc
        embeddings.extend(item["embedding"] for item in data["data"])
    return embeddings


def markdown_sections(text: str) -> Iterable[tuple[str, str]]:
    current_title = "文档正文"
    current_lines: List[str] = []

    for line in text.splitlines():
        heading = re.match(r"^(#{1,3})\s+(.+?)\s*$", line)
        if heading:
            if current_lines:
                yield current_title, "\n".join(current_lines).strip()
            current_title = heading.group(2).strip()
            current_lines = [line]
        else:
            current_lines.append(line)

    if current_lines:
        yield current_title, "\n".join(current_lines).strip()


def split_long_text(text: str, max_chars: int = 900, overlap: int = 120) -> List[str]:
    text = text.strip()
    if len(text) <= max_chars:
        return [text] if text else []

    chunks: List[str] = []
    start = 0
    while start < len(text):
        end = min(start + max_chars, len(text))
        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end == len(text):
            break
        start = max(0, end - overlap)
    return chunks


def load_chunks(docs_dir: Path) -> List[Chunk]:
    chunks: List[Chunk] = []
    for path in sorted(docs_dir.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        doc_title = next((line[2:].strip() for line in text.splitlines() if line.startswith("# ")), path.stem)
        for section_title, section_text in markdown_sections(text):
            for index, chunk_text in enumerate(split_long_text(section_text)):
                chunk_id = f"{path.stem}-{len(chunks):04d}"
                chunks.append(
                    Chunk(
                        chunk_id=chunk_id,
                        text=chunk_text,
                        metadata={
                            "source_file": path.name,
                            "doc_title": doc_title,
                            "section_title": section_title,
                        },
                    )
                )
    return chunks


def build_vector_db(reset: bool = True) -> None:
    chromadb = require_chromadb()
    chunks = load_chunks(DOCS_DIR)
    if not chunks:
        raise RuntimeError(f"没有找到可索引文档：{DOCS_DIR}")

    print(f"Loaded {len(chunks)} chunks from {DOCS_DIR}")
    embeddings = embed_texts([chunk.text for chunk in chunks])

    client = chromadb.PersistentClient(path=str(VECTOR_DIR))
    if reset:
        try:
            client.delete_collection(COLLECTION_NAME)
        except Exception:
            pass
    collection = client.get_or_create_collection(
        COLLECTION_NAME,
        metadata={
            "description": "Enterprise document chunks for hybrid Graph RAG",
            "hnsw:space": "cosine",
        },
    )
    collection.add(
        ids=[chunk.chunk_id for chunk in chunks],
        documents=[chunk.text for chunk in chunks],
        metadatas=[chunk.metadata for chunk in chunks],
        embeddings=embeddings,
    )

    summary = {
        "collection": COLLECTION_NAME,
        "chunk_count": len(chunks),
        "vector_dir": str(VECTOR_DIR),
        "embedding_model": embedding_model(),
        "source_docs": sorted(path.name for path in DOCS_DIR.glob("*.md")),
    }
    (VECTOR_DIR / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Chroma vector database for enterprise docs")
    parser.add_argument("--no-reset", action="store_true", help="Do not delete the existing collection before adding")
    args = parser.parse_args()
    try:
        build_vector_db(reset=not args.no_reset)
    except Exception as exc:
        print(f"构建向量数据库失败：{exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()

