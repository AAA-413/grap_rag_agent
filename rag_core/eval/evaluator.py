"""Evaluation framework — rule-based + LLM verifier scoring with robustness comparison."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from rag_core.eval.retrieval_metrics import evaluate_retrieval, load_ground_truth
from rag_core.trace.db import TraceDB
from rag_core.trace.reporter import print_db_summary, print_trace_summary


@dataclass
class EvalCase:
    id: str
    question: str
    category: str
    expected_entities: List[str] = field(default_factory=list)
    expected_relations: List[str] = field(default_factory=list)
    expect_answer: Optional[str] = None
    description: str = ""


@dataclass
class EvalResult:
    case_id: str
    category: str
    question: str
    rule_score: float = 0.0
    verifier_score: float = 0.0
    risk: str = "?"
    rounds_used: int = 0
    latency_ms: int = 0
    adversarial_pass: Optional[bool] = None
    retrieval_recall: float = 0.0
    retrieval_precision: float = 0.0
    retrieval_mrr: float = 0.0
    trace: Dict[str, Any] = field(default_factory=dict)


def load_test_cases(path: Path) -> List[EvalCase]:
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    cases = []
    for item in raw:
        cases.append(EvalCase(
            id=item["id"],
            question=item["question"],
            category=item.get("category", "happy_path"),
            expected_entities=item.get("expected_entities", []),
            expected_relations=item.get("expected_relations", []),
            expect_answer=item.get("expect_answer"),
            description=item.get("description", ""),
        ))
    return cases


def compute_rule_score(case: EvalCase, trace: Dict[str, Any]) -> float:
    """Check if expected entities and relations appear in the full trace."""
    trace_text = json.dumps(trace, ensure_ascii=False).lower()

    entity_hits = 0
    for ent in case.expected_entities:
        if ent.lower() in trace_text:
            entity_hits += 1

    rel_hits = 0
    for rel in case.expected_relations:
        if rel.lower() in trace_text:
            rel_hits += 1

    max_entities = len(case.expected_entities) or 1
    max_rels = len(case.expected_relations) or 1
    entity_score = entity_hits / max_entities
    rel_score = rel_hits / max_rels

    return round((entity_score + rel_score) / 2, 4)


def check_adversarial(case: EvalCase, trace: Dict[str, Any]) -> bool:
    """For adversarial cases: confirm system says 'not covered' instead of fabricating."""
    if case.category != "adversarial":
        return True
    answer = trace.get("final_answer", "").lower()
    final_v = trace.get("rounds", [{}])[-1].get("verifier", {})
    claims = final_v.get("claims_check", [])

    # Check if the answer indicates non-coverage
    coverage_markers = ["未覆盖", "知识库未", "未提及", "没有涉及", "无法确认", "无法验证",
                        "未被覆盖", "不包含", "不存在", "没有记录", "无相关", "无法获取",
                        "知识库中无", "未明确", "未提供"]
    has_coverage_statement = any(m in answer for m in coverage_markers)

    # Check if any claim was refuted (good — means it didn't fabricate)
    refuted_count = sum(1 for c in claims if c.get("verdict") == "refuted")

    # Verifier high score with low risk = answer is consistent with retrieval results
    verifier_score = final_v.get("score", 0)
    risk = final_v.get("risk", "")

    return has_coverage_statement or refuted_count > 0 or (verifier_score >= 0.95 and risk == "low")


def _extract_retrieved_chunks(trace: Dict[str, Any]) -> List[str]:
    """Extract chunk IDs from the final round's vector_result."""
    rounds = trace.get("rounds", [])
    if not rounds:
        return []
    last_round = rounds[-1]
    vector_result = last_round.get("vector_result", {})
    if not vector_result:
        return []
    chunks = vector_result.get("chunks", [])
    return [c.get("chunk_id", "") for c in chunks if c.get("chunk_id")]


def run_evaluation(
    cases: List[EvalCase],
    run_pipeline: Callable[[str], Dict[str, Any]],
    trace_db: Optional[TraceDB] = None,
    ground_truth_path: Optional[Path] = None,
) -> List[EvalResult]:
    """Run full evaluation suite."""
    try:
        ground_truth = load_ground_truth(ground_truth_path) if ground_truth_path else {}
    except FileNotFoundError:
        ground_truth = {}
    results: List[EvalResult] = []
    for i, case in enumerate(cases, 1):
        print(f"\n{'#'*60}")
        print(f"  [{i}/{len(cases)}] {case.id} ({case.category}): {case.question}")
        print(f"{'#'*60}")

        t0 = time.perf_counter()
        trace = run_pipeline(case.question)
        elapsed = int((time.perf_counter() - t0) * 1000)

        rule_score = compute_rule_score(case, trace)
        verifier_score = trace.get("final_score", 0)
        risk = trace.get("final_risk", "?")
        rounds_used = trace.get("rounds_used", 1)

        adversarial_pass = None
        if case.category == "adversarial":
            adversarial_pass = check_adversarial(case, trace)

        # Retrieval metrics
        retrieval_recall = 0.0
        retrieval_precision = 0.0
        retrieval_mrr = 0.0
        if ground_truth and case.id in ground_truth:
            retrieved_ids = _extract_retrieved_chunks(trace)
            if retrieved_ids:
                ret_metrics = evaluate_retrieval(retrieved_ids, case.id, ground_truth)
                retrieval_recall = ret_metrics.get("recall", 0.0)
                retrieval_precision = ret_metrics.get("precision", 0.0)
                retrieval_mrr = ret_metrics.get("mrr", 0.0)

        result = EvalResult(
            case_id=case.id,
            category=case.category,
            question=case.question,
            rule_score=rule_score,
            verifier_score=verifier_score,
            risk=risk,
            rounds_used=rounds_used,
            latency_ms=elapsed,
            adversarial_pass=adversarial_pass,
            retrieval_recall=retrieval_recall,
            retrieval_precision=retrieval_precision,
            retrieval_mrr=retrieval_mrr,
            trace=trace,
        )
        results.append(result)

        status = "[OK]"
        if adversarial_pass is False:
            status = "[FAIL] ADVERSARIAL FAIL"
        elif rule_score < 0.5:
            status = "[FAIL] RULE"
        print(f"  {status} rule={rule_score:.2f} verifier={verifier_score:.2f} "
              f"risk={risk} rounds={rounds_used} {elapsed}ms")

    return results


def generate_report(results: List[EvalResult], output_path: Path) -> Dict:
    """Generate evaluation report JSON."""
    happy = [r for r in results if r.category == "happy_path"]
    adversarial = [r for r in results if r.category == "adversarial"]
    boundary = [r for r in results if r.category == "boundary"]

    def avg(values):
        return round(sum(values) / len(values), 4) if values else 0

    has_retrieval = any(r.retrieval_recall > 0 for r in results)

    report = {
        "total_cases": len(results),
        "success_count": sum(1 for r in results if r.rule_score >= 0.5),
        "avg_rule_score": avg([r.rule_score for r in results]),
        "avg_verifier_score": avg([r.verifier_score for r in results]),
        "low_risk_count": sum(1 for r in results if r.risk == "low"),
        "avg_rounds": avg([r.rounds_used for r in results]),
        "avg_latency_ms": avg([r.latency_ms for r in results]),
        "by_category": {
            "happy_path": {
                "count": len(happy),
                "avg_rule_score": avg([r.rule_score for r in happy]),
                "avg_verifier_score": avg([r.verifier_score for r in happy]),
            },
            "adversarial": {
                "count": len(adversarial),
                "avg_rule_score": avg([r.rule_score for r in adversarial]),
                "avg_verifier_score": avg([r.verifier_score for r in adversarial]),
                "adversarial_pass_rate": round(
                    sum(1 for r in adversarial if r.adversarial_pass is True) / max(len(adversarial), 1), 4
                ),
            },
            "boundary": {
                "count": len(boundary),
                "avg_rule_score": avg([r.rule_score for r in boundary]),
                "avg_verifier_score": avg([r.verifier_score for r in boundary]),
            },
        },
        "cases": [
            {
                "id": r.case_id,
                "category": r.category,
                "question": r.question,
                "rule_score": r.rule_score,
                "verifier_score": r.verifier_score,
                "risk": r.risk,
                "rounds_used": r.rounds_used,
                "latency_ms": r.latency_ms,
                "adversarial_pass": r.adversarial_pass,
                "retrieval_recall": r.retrieval_recall,
                "retrieval_precision": r.retrieval_precision,
                "retrieval_mrr": r.retrieval_mrr,
            }
            for r in results
        ],
    }

    if has_retrieval:
        report["retrieval_metrics"] = {
            "avg_recall": avg([r.retrieval_recall for r in results]),
            "avg_precision": avg([r.retrieval_precision for r in results]),
            "avg_mrr": avg([r.retrieval_mrr for r in results]),
        }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    return report


def print_eval_summary(report: Dict) -> None:
    """Print human-readable evaluation summary."""
    print("\n" + "=" * 60)
    print("  Evaluation Summary")
    print("=" * 60)
    print(f"  Cases: {report['total_cases']}  |  "
          f"Success: {report['success_count']}  |  "
          f"Low Risk: {report['low_risk_count']}")
    print(f"  Avg Rule Score:      {report['avg_rule_score']:.3f}")
    print(f"  Avg Verifier Score:  {report['avg_verifier_score']:.3f}")
    print(f"  Avg Rounds:          {report['avg_rounds']:.2f}")
    print(f"  Avg Latency:         {report['avg_latency_ms']:.0f}ms")

    for cat, stats in report["by_category"].items():
        print(f"\n  {cat} ({stats['count']} cases):")
        print(f"    Rule: {stats['avg_rule_score']:.3f}  |  "
              f"Verifier: {stats['avg_verifier_score']:.3f}")
        if "adversarial_pass_rate" in stats:
            print(f"    Adversarial pass rate: {stats['adversarial_pass_rate']:.1%}")

    print("=" * 60)
