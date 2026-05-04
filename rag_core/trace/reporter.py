"""Terminal reporter — prints human-readable trace summaries (ASCII-safe)."""

from __future__ import annotations

from typing import Any, Dict, Optional

from rag_core.trace.db import TraceDB


def print_round_summary(round_num: int, verifier_output: Dict[str, Any],
                        round_comparison: Optional[Dict] = None) -> None:
    """Print a single round's verification summary."""
    score = verifier_output.get("score", 0)
    risk = verifier_output.get("risk", "?")
    claims = verifier_output.get("claims_check", [])

    refuted = sum(1 for c in claims if c.get("verdict") == "refuted")
    confirmed = sum(1 for c in claims if c.get("verdict") == "confirmed")
    unverifiable = sum(1 for c in claims if c.get("verdict") == "unverifiable")

    print(f"\n{'─' * 40}")
    print(f"  Round {round_num}  |  Score: {score:.2f}  |  Risk: {risk}")
    print(f"  Claims: [ok]{confirmed}  [FLAG]{refuted}  [?]{unverifiable}")

    if round_comparison:
        prev = round_comparison.get("previous_score", 0)
        delta = round_comparison.get("delta", 0)
        resolved = round_comparison.get("issues_resolved", [])
        new = round_comparison.get("new_issues", [])
        remaining = round_comparison.get("issues_remaining", [])
        print(f"  vs Round {round_num - 1} (score {prev:.2f}): delta={delta:+.2f}")
        if resolved:
            print(f"    RESOLVED: {', '.join(resolved)}")
        if remaining:
            print(f"    REMAINING: {', '.join(remaining)}")
        if new:
            print(f"    NEW: {', '.join(new)}")

    for claim in claims:
        if claim.get("verdict") == "refuted":
            icon = "[FLAG]"
        elif claim.get("verdict") == "confirmed":
            icon = "[ok]"
        else:
            icon = "[?]"
        print(f"  {icon} [{claim.get('severity', '?')}] {claim.get('claim', '')[:100]}")
        if claim.get("correct_value"):
            print(f"      Correct: {claim['correct_value']}")

    issues = verifier_output.get("issues_summary", [])
    if issues:
        print(f"  Issues: {issues}")

    hint = verifier_output.get("corrective_hint", "")
    if hint:
        print(f"  Hint: {hint}")


def print_trace_summary(trace: Dict[str, Any]) -> None:
    """Print full execution trace summary."""
    print("\n" + "=" * 60)
    print(f"Question: {trace.get('question', '')}")
    print(f"Strategy: {trace.get('strategy', '')}  |  Type: {trace.get('query_type', '')}")
    print(f"Rounds: {trace.get('rounds_used', 1)}  |  "
          f"Total: {trace.get('total_latency_ms', 0)}ms  |  "
          f"Final Score: {trace.get('final_score', '?:')}  |  "
          f"Risk: {trace.get('final_risk', '?')}")

    for rd in trace.get("rounds", []):
        verifier = rd.get("verifier", {})
        rc = verifier.get("round_comparison")
        print_round_summary(rd.get("round", 1), verifier, rc)


def print_db_summary(db: TraceDB) -> None:
    """Print aggregated statistics from the trace database."""
    stats = db.stats_summary()
    if stats.get("total_runs", 0) == 0:
        print("No traces in database yet.")
        return

    print("\n" + "=" * 60)
    print("Trace DB Summary")
    print("=" * 60)
    print(f"  Total runs:      {stats['total_runs']}")
    print(f"  Avg score:       {stats['avg_score']}")
    print(f"  Avg rounds:      {stats['avg_rounds']}")
    print(f"  Avg latency:     {stats['avg_latency_ms']}ms")
    print(f"  Low risk rate:   {stats['low_risk_rate']:.1%}")

    trend = db.trend_score(7)
    if trend:
        print("\n  Last 7 days:")
        for row in trend[:7]:
            print(f"    {row['day']}: avg_score={row['avg_score']}, "
                  f"queries={row['total_queries']}, avg_lat={row['avg_latency_ms']}ms")

    hal = db.hallucination_rate(7)
    if hal:
        print("\n  Hallucination rate (7 days):")
        for row in hal[:7]:
            print(f"    {row['day']}: {row['rate']:.1%} ({row['hallucinations']}/{row['total']})")

    recent = db.recent_issues(10)
    if recent:
        print("\n  Recent issues:")
        for r in recent[:5]:
            print(f"    [{r['severity']}] {r['issue_type']}: {r['detail'][:100]}")
    print("=" * 60)
