"""CLI for the incremental knowledge graph extraction pipeline.

Usage:
    python scripts/run_kg_pipeline.py                  # incremental (default)
    python scripts/run_kg_pipeline.py --full            # full re-extraction
    python scripts/run_kg_pipeline.py --no-llm-resolve  # skip LLM entity resolution
    python scripts/run_kg_pipeline.py --schema-check    # validate schema YAML only
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Ensure project root is on sys.path
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from rag_core.client import LLMClient
from rag_core.config import AppConfig
from rag_core.kg.entity_resolver import EntityResolver
from rag_core.kg.pipeline import (
    PipelineResult,
    detect_changes,
    print_pipeline_result,
    run_full,
    run_incremental,
)
from rag_core.kg.schema import (
    KNOWN_ENTITIES,
    NODE_LABELS,
    RELATIONSHIP_TYPES,
    reload_schema,
)


def schema_check() -> None:
    """Validate and print schema configuration."""
    print("Schema validation:")
    print(f"  Node labels: {len(NODE_LABELS)}")
    for label, info in NODE_LABELS.items():
        print(f"    - {label}: {info['description']} ({len(info['attributes'])} attrs)")
    print(f"  Relationship types: {len(RELATIONSHIP_TYPES)}")
    for rtype, info in RELATIONSHIP_TYPES.items():
        from_labels = "/".join(info["from"])
        to_labels = "/".join(info["to"])
        print(f"    - {rtype}: {from_labels} -> {to_labels}")
    print(f"  Known entities: {sum(len(v) for v in KNOWN_ENTITIES.values())}")
    print("  Schema OK.")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Incremental knowledge graph extraction pipeline"
    )
    parser.add_argument(
        "--full", action="store_true",
        help="Full re-extraction (ignore manifest, reprocess all docs)"
    )
    parser.add_argument(
        "--no-llm-resolve", action="store_true",
        help="Skip LLM-based entity resolution (rule-based only)"
    )
    parser.add_argument(
        "--schema-check", action="store_true",
        help="Validate schema YAML and exit"
    )
    parser.add_argument(
        "--schema-path", type=str, default=None,
        help="Path to custom kg_schema.yaml"
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Detect changes without extracting"
    )
    args = parser.parse_args()

    # Load custom schema if provided
    if args.schema_path:
        reload_schema(Path(args.schema_path))

    if args.schema_check:
        schema_check()
        return

    # Dry run: just show what would be processed
    if args.dry_run:
        new_paths, skipped = detect_changes()
        print(f"New/changed docs: {len(new_paths)}")
        for p in new_paths:
            print(f"  + {p.name}")
        print(f"Unchanged (would skip): {len(skipped)}")
        for name in skipped:
            print(f"  - {name}")
        return

    # Load config and create client
    cfg = AppConfig.load()
    client = LLMClient(
        primary=cfg.kg_model,
        fallback=cfg.fallback_model,
        max_retries=cfg.retry,
        timeout=cfg.timeout,
    )

    # Create entity resolver
    use_llm = not args.no_llm_resolve
    resolver = EntityResolver(client, use_llm=use_llm)

    # Run pipeline
    if args.full:
        result: PipelineResult = run_full(client, resolver=resolver)
    else:
        result = run_incremental(client, resolver=resolver)

    print_pipeline_result(result)


if __name__ == "__main__":
    main()
