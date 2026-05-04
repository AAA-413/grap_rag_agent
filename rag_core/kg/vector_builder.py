"""Incremental vector database builder.

Adds only new/changed document chunks to ChromaDB, preserving existing embeddings.
Uses the same manifest tracking as the KG pipeline.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Dict, List, Tuple

from rag_core.config import AppConfig

ROOT = Path(__file__).resolve().parents[2]
DOCS_DIR = ROOT / "enterprise_docs"
VECTOR_DIR = ROOT / "vector_db"
COLLECTION_NAME = "enterprise_docs"
VECTOR_MANIFEST_PATH = VECTOR_DIR / "vector_manifest.json"


def _file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def _load_vector_manifest() -> Dict[str, str]:
    """Load filename -> content_hash mapping."""
    if not VECTOR_MANIFEST_PATH.exists():
        return {}
    with open(VECTOR_MANIFEST_PATH, encoding="utf-8") as f:
        return json.load(f)


def _save_vector_manifest(manifest: Dict[str, str]) -> None:
    VECTOR_DIR.mkdir(parents=True, exist_ok=True)
    with open(VECTOR_MANIFEST_PATH, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)


def _markdown_sections(text: str) -> List[Tuple[str, str]]:
    """Split markdown by H1-H3 headings."""
    sections = []
    current_title = "文档正文"
    current_lines: List[str] = []

    for line in text.splitlines():
        heading = re.match(r"^(#{1,3})\s+(.+?)\s*$", line)
        if heading:
            if current_lines:
                sections.append((current_title, "\n".join(current_lines).strip()))
            current_title = heading.group(2).strip()
            current_lines = [line]
        else:
            current_lines.append(line)

    if current_lines:
        sections.append((current_title, "\n".join(current_lines).strip()))
    return sections


def _split_long_text(text: str, max_chars: int = 900, overlap: int = 120) -> List[str]:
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


def _embed_texts(texts: List[str], cfg: AppConfig) -> List[List[float]]:
    """Call embedding API via HTTP."""
    import urllib.request
    import urllib.error

    model = cfg.embedding_model.model
    endpoint = cfg.embedding_model.base_url.rstrip("/")
    if not endpoint.endswith("/embeddings"):
        endpoint = endpoint + "/embeddings"

    embeddings: List[List[float]] = []
    batch_size = 8
    for start in range(0, len(texts), batch_size):
        batch = texts[start: start + batch_size]
        payload = {"model": model, "input": batch}
        request = urllib.request.Request(
            endpoint,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            method="POST",
            headers={
                "Authorization": f"Bearer {cfg.embedding_model.api_key}",
                "Content-Type": "application/json",
            },
        )
        with urllib.request.urlopen(request, timeout=120) as response:
            data = json.loads(response.read().decode("utf-8"))
        embeddings.extend(item["embedding"] for item in data["data"])
    return embeddings


def build_incremental(
    doc_dir: Path | None = None,
    vector_dir: Path | None = None,
    force_rebuild: bool = False,
) -> Dict:
    """Build vector DB incrementally — only add new/changed documents.

    Args:
        doc_dir: directory containing .md files.
        vector_dir: ChromaDB persistent directory.
        force_rebuild: if True, drop and rebuild the entire collection.

    Returns:
        summary dict with chunk counts and status.
    """
    try:
        import chromadb
    except ImportError:
        raise RuntimeError("缺少 chromadb。请运行: pip install chromadb")

    doc_dir = doc_dir or DOCS_DIR
    vector_dir = vector_dir or VECTOR_DIR
    cfg = AppConfig.load()

    manifest = _load_vector_manifest()
    client = chromadb.PersistentClient(path=str(vector_dir))

    if force_rebuild:
        try:
            client.delete_collection(COLLECTION_NAME)
        except Exception:
            pass
        manifest = {}

    collection = client.get_or_create_collection(
        COLLECTION_NAME,
        metadata={
            "description": "Enterprise document chunks for hybrid Graph RAG",
            "hnsw:space": "cosine",
        },
    )

    # Detect changes
    new_docs: List[str] = []
    skipped_docs: List[str] = []
    for path in sorted(doc_dir.glob("*.md")):
        current_hash = _file_hash(path)
        if path.name in manifest and manifest[path.name] == current_hash:
            skipped_docs.append(path.name)
        else:
            new_docs.append(path.name)

    if not new_docs:
        return {
            "status": "no_changes",
            "new_docs": 0,
            "skipped_docs": len(skipped_docs),
            "total_chunks": collection.count(),
        }

    # Process new/changed docs: first remove old chunks if doc was updated
    for doc_name in new_docs:
        # Delete existing chunks from this doc (if updating)
        try:
            existing = collection.get(where={"source_file": doc_name})
            if existing and existing["ids"]:
                collection.delete(ids=existing["ids"])
        except Exception:
            pass  # Collection might be empty or where filter not supported

    # Chunk new documents
    all_chunks: List[Dict] = []
    chunk_id_counter = collection.count()
    for doc_name in new_docs:
        path = doc_dir / doc_name
        text = path.read_text(encoding="utf-8")
        doc_title = next(
            (line[2:].strip() for line in text.splitlines() if line.startswith("# ")),
            path.stem,
        )
        for section_title, section_text in _markdown_sections(text):
            for chunk_text in _split_long_text(section_text):
                chunk_id = f"{path.stem}-{chunk_id_counter:04d}"
                all_chunks.append({
                    "id": chunk_id,
                    "text": chunk_text,
                    "metadata": {
                        "source_file": doc_name,
                        "doc_title": doc_title,
                        "section_title": section_title,
                    },
                })
                chunk_id_counter += 1

    if not all_chunks:
        return {
            "status": "no_chunks",
            "new_docs": len(new_docs),
            "skipped_docs": len(skipped_docs),
            "total_chunks": collection.count(),
        }

    # Embed and add
    embeddings = _embed_texts([c["text"] for c in all_chunks], cfg)
    collection.add(
        ids=[c["id"] for c in all_chunks],
        documents=[c["text"] for c in all_chunks],
        metadatas=[c["metadata"] for c in all_chunks],
        embeddings=embeddings,
    )

    # Update manifest
    for doc_name in new_docs:
        manifest[doc_name] = _file_hash(doc_dir / doc_name)
    _save_vector_manifest(manifest)

    return {
        "status": "ok",
        "new_docs": len(new_docs),
        "new_chunks": len(all_chunks),
        "skipped_docs": len(skipped_docs),
        "total_chunks": collection.count(),
    }
