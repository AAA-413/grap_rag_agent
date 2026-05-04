"""Knowledge graph schema: labels, relationships, JSON Schema for LLM extraction.

All definitions are loaded from profiles/kg_schema.yaml.
To customize for a different enterprise, edit the YAML file — no code changes needed.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Set

import yaml

_SCHEMA_DIR = Path(__file__).resolve().parents[2] / "profiles"
_DEFAULT_SCHEMA_PATH = _SCHEMA_DIR / "kg_schema.yaml"


def load_schema(path: Path | None = None) -> Dict[str, Any]:
    """Load schema from YAML file and return raw dict."""
    path = path or _DEFAULT_SCHEMA_PATH
    if not path.exists():
        raise FileNotFoundError(
            f"KG schema not found: {path}\n"
            f"Copy profiles/kg_schema.yaml from the project template."
        )
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def _build_schema_text(node_labels: dict, rel_types: dict) -> str:
    """Generate human-readable schema text for LLM prompts."""
    lines = ["Node labels:"]
    for label, info in node_labels.items():
        attrs = ", ".join(info["attributes"])
        lines.append(f"- {label}({attrs})")

    lines.append("")
    lines.append("Relationship types:")
    for rtype, info in rel_types.items():
        from_labels = "/".join(info["from"])
        to_labels = "/".join(info["to"])
        lines.append(f"- {rtype}: {from_labels} -> {to_labels}")

    return "\n".join(lines)


def _build_extraction_json_schema(node_labels: dict, rel_types: dict) -> dict:
    """Build JSON Schema for extraction output validation."""
    return {
        "type": "object",
        "required": ["entities", "relationships"],
        "properties": {
            "entities": {
                "type": "array",
                "items": {
                    "type": "object",
                    "required": ["name", "label", "evidence"],
                    "properties": {
                        "name": {"type": "string"},
                        "label": {"type": "string", "enum": list(node_labels.keys())},
                        "attributes": {"type": "object"},
                        "evidence": {"type": "string"},
                    },
                },
            },
            "relationships": {
                "type": "array",
                "items": {
                    "type": "object",
                    "required": ["from_entity", "relation_type", "to_entity", "evidence"],
                    "properties": {
                        "from_entity": {"type": "string"},
                        "relation_type": {"type": "string", "enum": list(rel_types.keys())},
                        "to_entity": {"type": "string"},
                        "evidence": {"type": "string"},
                    },
                },
            },
            "self_check": {
                "type": "object",
                "properties": {
                    "entity_types_covered": {"type": "array", "items": {"type": "string"}},
                    "relation_types_covered": {"type": "array", "items": {"type": "string"}},
                    "orphan_entities": {"type": "array", "items": {"type": "string"}},
                    "completeness_notes": {"type": "string"},
                },
            },
        },
    }


# ── Load schema on module import ──
_raw = load_schema()

NODE_LABELS: Dict[str, Dict] = _raw["node_labels"]
RELATIONSHIP_TYPES: Dict[str, Dict] = _raw["relationship_types"]
KNOWN_ENTITIES: Dict[str, List[str]] = _raw.get("known_entities", {})
ENTITY_ALIASES: Dict[str, List[str]] = _raw.get("entity_aliases", {})

# Build reverse alias map: alias -> canonical_name
ALIAS_TO_CANONICAL: Dict[str, str] = {}
for canonical, aliases in ENTITY_ALIASES.items():
    for alias in aliases:
        ALIAS_TO_CANONICAL[alias] = canonical

FORBIDDEN_CYPHER: Set[str] = set(_raw.get("cypher", {}).get("forbidden_keywords", []))
REQUIRED_CYPHER_KEYWORDS: List[str] = _raw.get("cypher", {}).get("required_keywords", ["RETURN", "MATCH"])

SCHEMA_TEXT: str = _build_schema_text(NODE_LABELS, RELATIONSHIP_TYPES)
EXTRACTION_JSON_SCHEMA: Dict = _build_extraction_json_schema(NODE_LABELS, RELATIONSHIP_TYPES)


def reload_schema(path: Path | None = None) -> None:
    """Reload schema from YAML (useful after hot-editing the config)."""
    global NODE_LABELS, RELATIONSHIP_TYPES, KNOWN_ENTITIES
    global ENTITY_ALIASES, ALIAS_TO_CANONICAL
    global FORBIDDEN_CYPHER, REQUIRED_CYPHER_KEYWORDS
    global SCHEMA_TEXT, EXTRACTION_JSON_SCHEMA

    _raw_new = load_schema(path)
    NODE_LABELS.clear()
    NODE_LABELS.update(_raw_new["node_labels"])
    RELATIONSHIP_TYPES.clear()
    RELATIONSHIP_TYPES.update(_raw_new["relationship_types"])
    KNOWN_ENTITIES.clear()
    KNOWN_ENTITIES.update(_raw_new.get("known_entities", {}))
    ENTITY_ALIASES.clear()
    ENTITY_ALIASES.update(_raw_new.get("entity_aliases", {}))
    ALIAS_TO_CANONICAL.clear()
    for canonical, aliases in ENTITY_ALIASES.items():
        for alias in aliases:
            ALIAS_TO_CANONICAL[alias] = canonical
    FORBIDDEN_CYPHER.clear()
    FORBIDDEN_CYPHER.update(_raw_new.get("cypher", {}).get("forbidden_keywords", []))
    REQUIRED_CYPHER_KEYWORDS.clear()
    REQUIRED_CYPHER_KEYWORDS.extend(_raw_new.get("cypher", {}).get("required_keywords", ["RETURN", "MATCH"]))
    SCHEMA_TEXT = _build_schema_text(NODE_LABELS, RELATIONSHIP_TYPES)
    EXTRACTION_JSON_SCHEMA.clear()
    EXTRACTION_JSON_SCHEMA.update(_build_extraction_json_schema(NODE_LABELS, RELATIONSHIP_TYPES))
