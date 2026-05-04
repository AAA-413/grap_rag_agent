"""Trace SQLite DB — persists full execution traces with trend views."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, List, Optional


class TraceDB:
    """SQLite-backed trace database for QA execution history."""

    def __init__(self, db_path: Path):
        self.db_path = db_path
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS traces (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    question TEXT NOT NULL,
                    strategy TEXT,
                    query_type TEXT,
                    rounds_used INTEGER DEFAULT 1,
                    final_score REAL,
                    final_risk TEXT,
                    total_latency_ms INTEGER,
                    answer_text TEXT,
                    cypher TEXT,
                    full_trace_json TEXT
                );

                CREATE TABLE IF NOT EXISTS trace_issues (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    trace_id INTEGER NOT NULL,
                    round_num INTEGER NOT NULL,
                    issue_type TEXT NOT NULL,
                    severity TEXT,
                    detail TEXT,
                    FOREIGN KEY (trace_id) REFERENCES traces(id)
                );

                CREATE TABLE IF NOT EXISTS trace_claims (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    trace_id INTEGER NOT NULL,
                    round_num INTEGER NOT NULL,
                    claim TEXT,
                    verdict TEXT,
                    source TEXT,
                    correct_value TEXT,
                    severity TEXT,
                    FOREIGN KEY (trace_id) REFERENCES traces(id)
                );

                CREATE VIEW IF NOT EXISTS trend_score AS
                SELECT date(timestamp) as day,
                       COUNT(*) as total_queries,
                       ROUND(AVG(final_score), 3) as avg_score,
                       ROUND(AVG(total_latency_ms), 0) as avg_latency_ms,
                       ROUND(AVG(rounds_used), 2) as avg_rounds
                FROM traces
                GROUP BY date(timestamp)
                ORDER BY day;

                CREATE VIEW IF NOT EXISTS trend_issues AS
                SELECT date(t.timestamp) as day,
                       ti.issue_type,
                       COUNT(*) as count
                FROM traces t
                JOIN trace_issues ti ON t.id = ti.trace_id
                GROUP BY day, ti.issue_type
                ORDER BY day;

                CREATE VIEW IF NOT EXISTS hallucination_rate AS
                SELECT date(t.timestamp) as day,
                       COUNT(DISTINCT t.id) as total,
                       COUNT(DISTINCT CASE WHEN ti.issue_type = 'hallucination' THEN t.id END) as hallucinations,
                       ROUND(COUNT(DISTINCT CASE WHEN ti.issue_type = 'hallucination' THEN t.id END) * 1.0 / NULLIF(COUNT(DISTINCT t.id), 0), 3) as rate
                FROM traces t
                LEFT JOIN trace_issues ti ON t.id = ti.trace_id
                GROUP BY day
                ORDER BY day;
            """)

    def insert(self, trace: Dict[str, Any]) -> int:
        """Insert a full trace record. Returns trace id."""
        issues = []
        claims = []
        all_rounds = trace.get("rounds", [])

        for rd in all_rounds:
            verifier = rd.get("verifier", {})
            for iss in verifier.get("issues_summary", []):
                if iss.get("count", 1) > 0:  # skip issues with zero actual count
                    issues.append((rd.get("round", 1), iss.get("type", ""),
                                   iss.get("severity", ""), iss.get("detail", "")))
            for claim in verifier.get("claims_check", []):
                claims.append((rd.get("round", 1), claim.get("claim", ""),
                               claim.get("verdict", ""), claim.get("source", ""),
                               claim.get("correct_value", ""), claim.get("severity", "")))

        with self._connect() as conn:
            cursor = conn.execute(
                """INSERT INTO traces (timestamp, question, strategy, query_type,
                   rounds_used, final_score, final_risk, total_latency_ms,
                   answer_text, cypher, full_trace_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    time.strftime("%Y-%m-%d %H:%M:%S"),
                    trace.get("question", ""),
                    trace.get("strategy", ""),
                    trace.get("query_type", ""),
                    trace.get("rounds_used", 1),
                    trace.get("final_score"),
                    trace.get("final_risk", ""),
                    trace.get("total_latency_ms", 0),
                    trace.get("final_answer", "")[:5000],
                    trace.get("cypher", ""),
                    json.dumps(trace, ensure_ascii=False),
                ),
            )
            trace_id = cursor.lastrowid

            for (rn, itype, sev, detail) in issues:
                conn.execute(
                    "INSERT INTO trace_issues (trace_id, round_num, issue_type, severity, detail) VALUES (?,?,?,?,?)",
                    (trace_id, rn, itype, sev, detail),
                )
            for (rn, claim, verdict, source, correct, sev) in claims:
                conn.execute(
                    "INSERT INTO trace_claims (trace_id, round_num, claim, verdict, source, correct_value, severity) VALUES (?,?,?,?,?,?,?)",
                    (trace_id, rn, claim, verdict, source, correct, sev),
                )

        return trace_id

    def trend_score(self, days: int = 30) -> List[Dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM trend_score ORDER BY day DESC LIMIT ?", (days,)
            ).fetchall()
        return [dict(r) for r in rows]

    def hallucination_rate(self, days: int = 30) -> List[Dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM hallucination_rate ORDER BY day DESC LIMIT ?", (days,)
            ).fetchall()
        return [dict(r) for r in rows]

    def recent_issues(self, limit: int = 20) -> List[Dict]:
        with self._connect() as conn:
            rows = conn.execute(
                """SELECT t.question, ti.round_num, ti.issue_type, ti.severity, ti.detail, t.timestamp
                   FROM trace_issues ti
                   JOIN traces t ON ti.trace_id = t.id
                   ORDER BY t.id DESC LIMIT ?""",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def stats_summary(self) -> Dict[str, Any]:
        with self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) as n FROM traces").fetchone()["n"]
            if total == 0:
                return {"total_runs": 0}
            avg_score = conn.execute("SELECT AVG(final_score) as s FROM traces").fetchone()["s"]
            avg_rounds = conn.execute("SELECT AVG(rounds_used) as r FROM traces").fetchone()["r"]
            avg_latency = conn.execute("SELECT AVG(total_latency_ms) as l FROM traces").fetchone()["l"]
            low_risk = conn.execute(
                "SELECT COUNT(*) as n FROM traces WHERE final_risk='low'"
            ).fetchone()["n"]
            return {
                "total_runs": total,
                "avg_score": round(avg_score, 3) if avg_score else 0,
                "avg_rounds": round(avg_rounds, 2) if avg_rounds else 0,
                "avg_latency_ms": round(avg_latency, 0) if avg_latency else 0,
                "low_risk_rate": round(low_risk / total, 3) if total else 0,
            }
