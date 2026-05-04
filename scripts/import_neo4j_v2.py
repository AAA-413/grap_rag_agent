"""Import LLM-extracted KG into Neo4j via file-based cypher-shell."""

import csv
import subprocess
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LLM_OUTPUT = ROOT / "llm_graph_output"
NEO4J_USER = os.environ.get("NEO4J_USER", "neo4j")
NEO4J_PASSWORD = os.environ.get("NEO4J_PASSWORD", "enterpriseRag2026")


def run_cypher_file(cypher_path: Path) -> str:
    """Execute a Cypher script file via docker cypher-shell."""
    cmd = [
        "docker", "compose", "exec", "-T", "neo4j",
        "cypher-shell", "-u", NEO4J_USER, "-p", NEO4J_PASSWORD,
    ]
    with open(cypher_path, "r", encoding="utf-8") as f:
        result = subprocess.run(
            cmd, stdin=f, capture_output=True, text=True, timeout=120,
            encoding="utf-8", errors="replace",
        )
    if result.returncode != 0:
        error_msg = result.stderr.strip() if result.stderr else result.stdout.strip()
        raise RuntimeError(f"Cypher failed: {error_msg[:500]}")
    return result.stdout


def run_cypher(statement: str) -> str:
    """Execute a single Cypher statement."""
    cmd = [
        "docker", "compose", "exec", "-T", "neo4j",
        "cypher-shell", "-u", NEO4J_USER, "-p", NEO4J_PASSWORD,
        statement,
    ]
    result = subprocess.run(
        cmd, capture_output=True, text=True, timeout=60,
        encoding="utf-8", errors="replace",
    )
    if result.returncode != 0:
        raise RuntimeError(f"Cypher failed: {result.stderr[:300]}")
    return result.stdout


def main():
    # 1. Clear old graph
    print("Clearing old graph...")
    run_cypher("MATCH (n) DETACH DELETE n")
    print("  Done.")

    # 2. Create constraint
    print("Creating constraint...")
    try:
        run_cypher("CREATE CONSTRAINT entity_id IF NOT EXISTS FOR (n:Entity) REQUIRE n.node_id IS UNIQUE")
    except RuntimeError:
        pass  # may already exist
    print("  Done.")

    # 3. Generate import script
    nodes_path = LLM_OUTPUT / "llm_nodes.csv"
    with open(nodes_path, encoding="utf-8") as f:
        nodes = list(csv.DictReader(f))

    rels_path = LLM_OUTPUT / "llm_relationships.csv"
    with open(rels_path, encoding="utf-8") as f:
        rels = list(csv.DictReader(f))

    script_path = LLM_OUTPUT / "import_v2.cypher"
    with open(script_path, "w", encoding="utf-8") as f:
        # Deduplicate: entity can appear across multiple docs — keep first source_files
        seen_nodes = set()
        for i, n in enumerate(nodes):
            label = n["label"]
            name = n["name"].replace("'", "").replace('"', "")
            evidence = n.get("evidence", "")[:200].replace("'", "").replace('"', "")
            sf = n.get("source_files", "")
            node_id = f"{label}:{name}"
            if node_id in seen_nodes:
                continue
            seen_nodes.add(node_id)
            f.write(
                f"MERGE (n:Entity:{label} {{node_id: '{node_id}'}}) "
                f"SET n.name = '{name}', n.source_files = '{sf}', n.evidence = '{evidence}';"
                f"\n"
            )

        # Relationships: deduplicate same (from, type, to) triples
        seen_rels = set()
        for r in rels:
            from_id = r["start_id"]
            to_id = r["end_id"]
            rtype = r["type"]
            rel_key = (from_id, rtype, to_id)
            if rel_key in seen_rels:
                continue
            seen_rels.add(rel_key)
            evidence = r.get("evidence", "")[:200].replace("'", "").replace('"', "")
            f.write(
                f"MATCH (a:Entity {{node_id: '{from_id}'}}), (b:Entity {{node_id: '{to_id}'}}) "
                f"CREATE (a)-[:{rtype} {{evidence: '{evidence}'}}]->(b);\n"
            )

    print(f"Import script: {script_path} ({len(nodes)} nodes, {len(rels)} relationships)")

    # 4. Execute import
    print("Importing...")
    output = run_cypher_file(script_path)
    print("  Done.")

    # 5. Verify
    result = run_cypher("MATCH (n) RETURN count(n) AS total_nodes")
    print(f"  Total nodes: {result.strip()}")
    result = run_cypher("MATCH ()-[r]->() RETURN count(r) AS total_rels")
    print(f"  Total relationships: {result.strip()}")

    print("\nImport complete!")


if __name__ == "__main__":
    main()
