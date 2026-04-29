"""
Batch evaluator for the multi-agent hybrid QA pipeline.

It runs the questions in eval/test_questions.json and checks whether the
combined trace hits expected entities and relationship types.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List

from multi_agent_hybrid_qa import (
    BailianChatClient,
    LLMConfig,
    generate_cypher,
    graph_expansion_queries,
    plan_query,
    query_vector_db,
    run_cypher,
    synthesize_answer,
    verify_answer,
    combine_graph_results,
)


ROOT = Path(__file__).resolve().parents[1]
TEST_PATH = ROOT / "eval" / "test_questions.json"
OUTPUT_PATH = ROOT / "eval" / "hybrid_eval_report.json"


def run_one(client: BailianChatClient, case: Dict[str, Any]) -> Dict[str, Any]:
    question = case["question"]
    plan = plan_query(client, question)

    cypher = ""
    graph_result = ""
    if plan["strategy"] in {"graph", "hybrid"}:
        cypher_info = generate_cypher(client, plan.get("graph_question") or question)
        cypher = cypher_info["cypher"]
        primary_result = run_cypher(cypher)
        graph_result = combine_graph_results(cypher, primary_result, graph_expansion_queries(plan, question))

    evidences = []
    if plan["strategy"] in {"vector", "hybrid"}:
        evidences = query_vector_db(plan.get("vector_query") or question)

    answer = synthesize_answer(client, question, plan, cypher, graph_result, evidences)
    verification = verify_answer(client, question, plan, graph_result, evidences, answer)

    trace_text = "\n".join(
        [
            question,
            json.dumps(plan, ensure_ascii=False),
            cypher,
            graph_result,
            json.dumps(evidences, ensure_ascii=False),
            answer,
            json.dumps(verification, ensure_ascii=False),
        ]
    )
    expected_entities = case.get("expected_entities", [])
    expected_relations = case.get("expected_relations", [])
    hit_entities = [entity for entity in expected_entities if entity in trace_text]
    hit_relations = [rel for rel in expected_relations if re.search(rf"\b{re.escape(rel)}\b", trace_text)]
    missing_entities = [entity for entity in expected_entities if entity not in hit_entities]
    missing_relations = [rel for rel in expected_relations if rel not in hit_relations]

    expected_total = len(expected_entities) + len(expected_relations)
    hit_total = len(hit_entities) + len(hit_relations)
    rule_score = round(hit_total / expected_total, 4) if expected_total else 1.0

    return {
        "id": case.get("id", ""),
        "question": question,
        "strategy": plan.get("strategy"),
        "query_type": plan.get("query_type"),
        "cypher": cypher,
        "rule_score": rule_score,
        "llm_verifier_score": verification.get("score"),
        "risk": verification.get("risk"),
        "hit_entities": hit_entities,
        "missing_entities": missing_entities,
        "hit_relations": hit_relations,
        "missing_relations": missing_relations,
        "answer": answer,
        "verification": verification,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate multi-agent hybrid QA")
    parser.add_argument("--limit", type=int, default=None, help="Only evaluate the first N cases")
    args = parser.parse_args()

    cases = json.loads(TEST_PATH.read_text(encoding="utf-8"))
    if args.limit:
        cases = cases[: args.limit]

    client = BailianChatClient(LLMConfig.from_env())
    results: List[Dict[str, Any]] = []
    for index, case in enumerate(cases, 1):
        print(f"[{index}/{len(cases)}] {case['question']}")
        try:
            results.append(run_one(client, case))
            print(
                f"  rule_score={results[-1]['rule_score']} "
                f"verifier={results[-1]['llm_verifier_score']} risk={results[-1]['risk']}"
            )
        except Exception as exc:
            print(f"  failed: {exc}")
            results.append({"id": case.get("id", ""), "question": case["question"], "error": str(exc)})

    valid_results = [item for item in results if "error" not in item]
    summary = {
        "case_count": len(cases),
        "success_count": len(valid_results),
        "avg_rule_score": round(sum(item["rule_score"] for item in valid_results) / len(valid_results), 4)
        if valid_results
        else 0,
        "avg_llm_verifier_score": round(
            sum(float(item.get("llm_verifier_score") or 0) for item in valid_results) / len(valid_results),
            4,
        )
        if valid_results
        else 0,
        "low_risk_count": sum(1 for item in valid_results if item.get("risk") == "low"),
    }
    report = {"summary": summary, "results": results}
    OUTPUT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"Report written to: {OUTPUT_PATH}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"批量评估失败：{exc}", file=sys.stderr)
        sys.exit(1)

