"""Graph Tool — executes read-only Cypher against Neo4j via Docker cypher-shell."""

from __future__ import annotations

import os
import subprocess
from typing import Any, Dict, List

from rag_core.base_agent import BaseAgent


class GraphTool(BaseAgent):
    """Non-LLM agent: executes Cypher against Neo4j and returns structured results.

    Note: overrides run() entirely, as this is a tool, not an LLM agent.
    """

    def __init__(self, neo4j_user: str = "neo4j", neo4j_password: str = ""):
        super().__init__("graph_tool", None)  # type: ignore[arg-type]
        self._user = neo4j_user or os.getenv("NEO4J_USER", "neo4j")
        self._password = neo4j_password or os.getenv("NEO4J_PASSWORD", "")

    @property
    def system_prompt(self) -> str:
        return ""  # not used

    def run(self, cypher: str, **kwargs: Any) -> Dict[str, Any]:  # type: ignore[override]
        """Execute Cypher and return parsed result."""
        command = [
            "docker", "compose", "exec", "-T", "neo4j",
            "cypher-shell", "-u", self._user, "-p", self._password,
            cypher,
        ]
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=30,
                encoding="utf-8",
                errors="replace",
                cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            )
        except subprocess.TimeoutExpired:
            return {"error": "Cypher execution timed out (30s)", "nodes": [], "relationships": []}
        except FileNotFoundError:
            return {"error": "Docker not found or Neo4j container not running", "nodes": [], "relationships": []}

        if completed.returncode != 0:
            return {
                "error": completed.stderr.strip() or "Cypher execution failed",
                "nodes": [],
                "relationships": [],
            }

        output = completed.stdout.strip()
        return _parse_cypher_shell_output(output)


def _parse_cypher_shell_output(output: str) -> Dict[str, Any]:
    """Parse cypher-shell output into structured data.

    Handles two formats:
    1. CSV-style (default cypher-shell): header line + comma-separated data
    2. Pipe-separated table format (with column headers)
    """
    lines = [l.strip() for l in output.splitlines() if l.strip()]
    if not lines:
        return {"nodes": [], "relationships": [], "raw": output}

    result = {"raw": output, "rows": [], "columns": []}

    # Try pipe format first
    for i, line in enumerate(lines):
        if line.startswith("|") and not line.startswith("+-"):
            columns = [c.strip() for c in line.split("|")[1:-1]]
            result["columns"] = [c.strip('"') for c in columns]
            for data_line in lines[i + 1 :]:
                if data_line.startswith("+-") or not data_line.startswith("|"):
                    continue
                values = [v.strip().strip('"') for v in data_line.split("|")[1:-1]]
                if len(values) == len(result["columns"]):
                    row = dict(zip(result["columns"], values))
                    result["rows"].append(row)
            return result

    # Try CSV format: first line is column names, subsequent lines are data
    if "," in lines[0]:
        columns = [c.strip().strip('"') for c in lines[0].split(",")]
        result["columns"] = columns
        for line in lines[1:]:
            if "," in line:
                values = _split_csv_line(line)
                if len(values) == len(columns):
                    row = dict(zip(columns, values))
                    result["rows"].append(row)
        return result

    return result


def _split_csv_line(line: str) -> list:
    """Split a CSV line respecting quoted values."""
    import csv
    import io
    reader = csv.reader(io.StringIO(line))
    for row in reader:
        return [v.strip() for v in row]
    return [v.strip() for v in line.split(",")]
