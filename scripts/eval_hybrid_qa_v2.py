"""Batch evaluation for Level 3 hybrid QA pipeline (V2).

Supports 11-question 3D evaluation: 5 happy path + 3 adversarial + 3 boundary.
With optional dirty-document robustness comparison.

Usage:
  python scripts/eval_hybrid_qa_v2.py
  python scripts/eval_hybrid_qa_v2.py --profile accurate
  python scripts/eval_hybrid_qa_v2.py --dirty-doc  # robustness comparison
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Fix Windows GBK encoding issues for all print() calls
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from rag_core.config import AppConfig
from rag_core.client import LLMClient
from rag_core.trace.db import TraceDB
from rag_core.trace.reporter import print_db_summary
from rag_core.eval.evaluator import (
    EvalCase,
    EvalResult,
    load_test_cases,
    check_adversarial,
    compute_rule_score,
    run_evaluation,
    generate_report,
    print_eval_summary,
)


def main():
    parser = argparse.ArgumentParser(description="Level 3 Hybrid QA Batch Evaluation")
    parser.add_argument("--profile", choices=["fast", "accurate"], default="accurate",
                       help="Evaluation profile")
    parser.add_argument("--dirty-doc", action="store_true",
                       help="Run robustness comparison with dirty document")
    parser.add_argument("--limit", type=int, default=0,
                       help="Limit number of test cases")
    args = parser.parse_args()

    cfg = AppConfig.load()
    cfg.profile_name = args.profile
    if args.profile == "fast":
        cfg.max_rounds = 1
    else:
        cfg.max_rounds = 2

    # Build agents
    from rag_core.agents.planner import PlannerAgent, RevisionPlanner
    from rag_core.agents.cypher import CypherAgent
    from rag_core.agents.graph_tool import GraphTool
    from rag_core.agents.vector_tool import VectorTool
    from rag_core.agents.answer import AnswerAgent
    from rag_core.agents.verifier import VerifierAgent

    qa_client = LLMClient(
        primary=cfg.qa_model,
        fallback=cfg.fallback_model,
        max_retries=cfg.retry,
        timeout=cfg.timeout,
    )

    planner = PlannerAgent(qa_client, cfg.planner.temperature, cfg.planner.max_tokens)
    revision_planner = RevisionPlanner(qa_client, cfg.planner.temperature, cfg.planner.max_tokens)
    cypher_agent = CypherAgent(qa_client, cfg.cypher.temperature, cfg.cypher.max_tokens)
    graph_tool = GraphTool(cfg.neo4j_user, cfg.neo4j_password)
    vector_tool = VectorTool(embedding_config=cfg.embedding_model, qa_client=qa_client)
    answer_agent = AnswerAgent(qa_client, cfg.answer.temperature, cfg.answer.max_tokens)
    verifier = VerifierAgent(qa_client, cfg.verifier.temperature, cfg.verifier.max_tokens)

    agents = (planner, revision_planner, cypher_agent, graph_tool, vector_tool, answer_agent, verifier)

    trace_db = TraceDB(cfg.resolved_trace_db_path)

    # Load test cases
    test_path = ROOT / "eval" / "test_questions_v2.json"
    cases = load_test_cases(test_path)
    if args.limit > 0:
        cases = cases[:args.limit]

    print(f"Loaded {len(cases)} test cases from {test_path}")
    print(f"Profile: {args.profile}  |  Max rounds: {cfg.max_rounds}")

    # Define the pipeline runner
    from scripts.run_qa import _run_level3_pipeline

    def run_pipeline(question: str) -> dict:
        return _run_level3_pipeline(question, agents, cfg, trace_db)

    # Run evaluation
    ground_truth_path = ROOT / "eval" / "retrieval_ground_truth.json"
    results = run_evaluation(cases, run_pipeline, trace_db, ground_truth_path=ground_truth_path)

    # Generate report
    output_path = ROOT / "eval" / "hybrid_eval_report_v2.json"
    report = generate_report(results, output_path)
    print_eval_summary(report)

    # Robustness comparison (dirty doc)
    if args.dirty_doc:
        print("\n" + "=" * 60)
        print("  Robustness Comparison: Standard vs Dirty Document")
        print("=" * 60)
        # Run on a representative question with dirty doc present
        # The dirty doc (07_运维手册_Confluence导出.md) is already in enterprise_docs/
        # Pick q2 (troubleshooting) which should pull from both standard and dirty docs
        dirty_question = "支付回调失败怎么修复？"
        print(f"  Question: {dirty_question}")
        trace_dirty = run_pipeline(dirty_question)
        score_dirty = trace_dirty.get("final_score", 0)
        claims = trace_dirty.get("rounds", [{}])[-1].get("verifier", {}).get("claims_check", [])
        unverifiable = sum(1 for c in claims if c.get("verdict") == "unverifiable")
        print(f"  Dirty doc score: {score_dirty:.2f}  |  Unverifiable claims: {unverifiable}")
        print(f"  (Compare with clean run in eval report: avg={report['avg_verifier_score']:.3f})")

    # Show trace DB stats
    print_db_summary(trace_db)

    print(f"\nReport saved to: {output_path}")


if __name__ == "__main__":
    main()
