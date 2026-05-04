"""Entity Resolution — merge duplicate entities across documents.

Two-layer resolution:
  1. Rule-based: use ENTITY_ALIASES from kg_schema.yaml (fast, deterministic)
  2. LLM-based: ask LLM to identify aliases not in the alias table (slower, broader)

Output: a merge_map {alias_name -> canonical_name} that downstream consumers use
to rewrite entity references before writing to Neo4j.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Set, Tuple

from rag_core.client import LLMClient
from rag_core.kg.schema import ALIAS_TO_CANONICAL, ENTITY_ALIASES, KNOWN_ENTITIES, NODE_LABELS


def resolve_rule_based(entities: List[Dict[str, Any]]) -> Dict[str, str]:
    """Resolve entities using the alias table from kg_schema.yaml.

    Args:
        entities: list of {"name": str, "label": str, ...}

    Returns:
        merge_map: {alias_name -> canonical_name} for entities that need renaming.
    """
    merge_map: Dict[str, str] = {}
    all_canonical: Set[str] = set()

    # Collect all canonical names from KNOWN_ENTITIES and the entities themselves
    for names in KNOWN_ENTITIES.values():
        all_canonical.update(names)
    for e in entities:
        all_canonical.add(e["name"])

    # Check each entity name against alias table
    for e in entities:
        name = e["name"]
        # Direct alias match
        if name in ALIAS_TO_CANONICAL:
            canonical = ALIAS_TO_CANONICAL[name]
            if canonical != name:
                merge_map[name] = canonical
            continue

        # Fuzzy: check if name is a substring of any canonical or vice versa
        # (handles cases like "订单" matching "OrderService" when alias exists)
        for alias, canonical in ALIAS_TO_CANONICAL.items():
            if name == alias or (len(name) > 2 and name in alias) or (len(alias) > 2 and alias in name):
                if canonical != name:
                    merge_map[name] = canonical
                break

    return merge_map


def build_llm_resolution_prompt(entities: List[Dict[str, Any]], doc_content: str = "") -> str:
    """Build prompt for LLM to identify entity aliases."""
    # Group entities by label
    by_label: Dict[str, List[str]] = {}
    for e in entities:
        by_label.setdefault(e["label"], []).append(e["name"])

    entity_lines = []
    for label, names in by_label.items():
        entity_lines.append(f"- {label}: {', '.join(names)}")
    entity_desc = "\n".join(entity_lines)

    known_alias_lines = []
    for canonical, aliases in ENTITY_ALIASES.items():
        known_alias_lines.append(f"  {canonical} = {' = '.join(aliases)}")
    known_alias_text = "\n".join(known_alias_lines) if known_alias_lines else "  (无)"

    context_section = ""
    if doc_content:
        # Limit context to avoid token overflow
        trimmed = doc_content[:3000]
        context_section = f"""
【文档片段（用于辅助判断）】
```
{trimmed}
```"""

    return f"""你是一个企业知识图谱实体对齐专家。请检查以下实体列表，找出指向同一真实对象的不同名称。

【已有别名映射（无需重复报告）】
{known_alias_text}

【待检查实体】
{entity_desc}
{context_section}

请识别：
1. 中文名和英文名指向同一实体（如"订单服务"="OrderService"）
2. 缩写和全称指向同一实体（如"PS"="PaymentService"）
3. 不同文档中同一实体的不同叫法

输出格式 (JSON only):
{{
  "aliases": [
    {{"alias": "别名", "canonical": "标准名", "reason": "判断依据"}}
  ]
}}

如果没有发现新的别名，输出 {{"aliases": []}}。
只输出 JSON，不要输出其他内容。"""


def resolve_llm(
    client: LLMClient,
    entities: List[Dict[str, Any]],
    doc_content: str = "",
    temperature: float = 0.0,
) -> Dict[str, str]:
    """Resolve entities using LLM to find aliases not in the alias table.

    Args:
        client: LLM client for calling the model.
        entities: list of {"name": str, "label": str, ...}
        doc_content: optional document content for context.

    Returns:
        merge_map: {alias_name -> canonical_name} for newly discovered aliases.
    """
    if not entities:
        return {}

    prompt = build_llm_resolution_prompt(entities, doc_content)
    resp = client.chat(
        messages=[{"role": "user", "content": prompt}],
        temperature=temperature,
        max_tokens=2048,
    )

    # Parse response
    content = resp["content"].strip()
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        import re
        match = re.search(r"```(?:json)?\s*([\s\S]*?)```", content)
        if match:
            try:
                data = json.loads(match.group(1))
            except json.JSONDecodeError:
                return {}
        else:
            match = re.search(r"\{[\s\S]*\}", content)
            if match:
                try:
                    data = json.loads(match.group(0))
                except json.JSONDecodeError:
                    return {}
            else:
                return {}

    merge_map: Dict[str, str] = {}
    for item in data.get("aliases", []):
        alias = item.get("alias", "").strip()
        canonical = item.get("canonical", "").strip()
        if alias and canonical and alias != canonical:
            merge_map[alias] = canonical

    return merge_map


def apply_merge_map(entities: List[Dict[str, Any]], merge_map: Dict[str, str]) -> List[Dict[str, Any]]:
    """Apply merge map to entity list: rename aliases to canonical names.

    Deduplicates entities that now share the same canonical name.
    """
    if not merge_map:
        return entities

    seen: Dict[str, Dict[str, Any]] = {}
    for e in entities:
        name = e["name"]
        canonical = merge_map.get(name, name)
        if canonical in seen:
            # Merge: keep the one with more evidence, combine source_files
            existing = seen[canonical]
            if len(e.get("evidence", "")) > len(existing.get("evidence", "")):
                e["name"] = canonical
                seen[canonical] = e
            # Note: source_files merging is handled at the CSV/Neo4j level
        else:
            e["name"] = canonical
            seen[canonical] = e

    return list(seen.values())


def apply_merge_map_to_relationships(
    relationships: List[Dict[str, Any]], merge_map: Dict[str, str]
) -> List[Dict[str, Any]]:
    """Apply merge map to relationship list: rename entity references."""
    if not merge_map:
        return relationships

    for r in relationships:
        if r.get("from_entity") in merge_map:
            r["from_entity"] = merge_map[r["from_entity"]]
        if r.get("to_entity") in merge_map:
            r["to_entity"] = merge_map[r["to_entity"]]

    # Deduplicate relationships that are now identical after merging
    seen: Set[Tuple[str, str, str]] = set()
    unique = []
    for r in relationships:
        key = (r.get("from_entity", ""), r.get("relation_type", ""), r.get("to_entity", ""))
        if key not in seen:
            seen.add(key)
            unique.append(r)

    return unique


class EntityResolver:
    """Two-layer entity resolution: rule-based + LLM-based.

    Usage:
        resolver = EntityResolver(llm_client)
        merge_map = resolver.resolve(entities, doc_content)
        entities = apply_merge_map(entities, merge_map)
        relationships = apply_merge_map_to_relationships(relationships, merge_map)
    """

    def __init__(self, client: LLMClient | None = None, use_llm: bool = True):
        self.client = client
        self.use_llm = use_llm and client is not None

    def resolve(
        self,
        entities: List[Dict[str, Any]],
        doc_content: str = "",
    ) -> Dict[str, str]:
        """Run two-layer resolution and return the combined merge map."""
        # Layer 1: rule-based (instant, no API cost)
        rule_map = resolve_rule_based(entities)

        # Layer 2: LLM-based (only if enabled and client available)
        llm_map: Dict[str, str] = {}
        if self.use_llm and entities:
            # Filter out entities already resolved by rules
            unresolved = [e for e in entities if e["name"] not in rule_map]
            if unresolved:
                llm_map = resolve_llm(self.client, unresolved, doc_content)

        # Merge: rule-based takes precedence
        combined = {**llm_map, **rule_map}
        return combined

    def resolve_and_apply(
        self,
        entities: List[Dict[str, Any]],
        relationships: List[Dict[str, Any]],
        doc_content: str = "",
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, str]]:
        """Resolve, apply to both entities and relationships, return all three."""
        merge_map = self.resolve(entities, doc_content)
        entities = apply_merge_map(entities, merge_map)
        relationships = apply_merge_map_to_relationships(relationships, merge_map)
        return entities, relationships, merge_map
