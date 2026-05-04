"""Unified CLI for Graph RAG QA — supports V1 (legacy) and V2 (Level 3) modes.

Level 3 pipeline:
  1. Planner → strategy + entities
  2. Parallel: GraphTool + VectorTool (ThreadPoolExecutor)
  3. Answer Agent (Strict Grounding citations)
  4. Verifier (claims_check + issues_summary)
  5. Self-correcting loop (if needed, up to max_rounds)

Usage:
  python scripts/run_qa.py --mode v2 "支付回调失败怎么修？"
  python scripts/run_qa.py --mode v2 --profile accurate "问题"
  python scripts/run_qa.py --mode v1 "问题"   # legacy V1
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional

# Fix Windows GBK encoding issues for all print() calls
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from rag_core.config import AppConfig
from rag_core.client import LLMClient, ModelConfig
from rag_core.agents.planner import PlannerAgent, RevisionPlanner
from rag_core.agents.cypher import CypherAgent, validate_cypher
from rag_core.agents.graph_tool import GraphTool
from rag_core.agents.vector_tool import VectorTool
from rag_core.agents.answer import AnswerAgent
from rag_core.agents.verifier import VerifierAgent
from rag_core.trace.db import TraceDB
from rag_core.trace.reporter import print_trace_summary, print_db_summary


def _build_clients(cfg: AppConfig):
    """Create LLM clients for QA and fallback."""
    qa_client = LLMClient(
        primary=cfg.qa_model,
        fallback=cfg.fallback_model,
        max_retries=cfg.retry,
        timeout=cfg.timeout,
    )
    return qa_client


def _build_agents(qa_client: LLMClient, cfg: AppConfig):
    """Create all agents for the Level 3 pipeline."""
    planner = PlannerAgent(qa_client, cfg.planner.temperature, cfg.planner.max_tokens)
    revision_planner = RevisionPlanner(qa_client, cfg.planner.temperature, cfg.planner.max_tokens)
    cypher_agent = CypherAgent(qa_client, cfg.cypher.temperature, cfg.cypher.max_tokens)
    graph_tool = GraphTool(cfg.neo4j_user, cfg.neo4j_password)
    vector_tool = VectorTool(embedding_config=cfg.embedding_model, qa_client=qa_client)
    answer_agent = AnswerAgent(qa_client, cfg.answer.temperature, cfg.answer.max_tokens)
    verifier = VerifierAgent(qa_client, cfg.verifier.temperature, cfg.verifier.max_tokens)
    return planner, revision_planner, cypher_agent, graph_tool, vector_tool, answer_agent, verifier


def _parallel_retrieve(
    cypher_agent: CypherAgent,
    graph_tool: GraphTool,
    vector_tool: VectorTool,
    graph_query: str,
    vector_query: str,
    vector_top_k: int,
    strategy: str,
    use_hyde: bool = False,
    use_multi_query: bool = False,
    query_type: str = "general",
) -> tuple[Optional[Dict], Optional[Dict], str]:
    """Run Graph and Vector retrieval in parallel via ThreadPoolExecutor."""
    graph_result: Optional[Dict] = None
    vector_result: Optional[Dict] = None
    cypher = ""

    def _do_graph():
        """Generate Cypher then execute."""
        nonlocal cypher
        cypher_out = cypher_agent.run(graph_query)
        cypher = cypher_out.get("cypher", "")
        if cypher:
            try:
                validated = validate_cypher(cypher)
                return graph_tool.run(validated)
            except ValueError as e:
                return {"error": str(e), "cypher": cypher}
        return {"error": "Cypher generation failed", "raw": cypher_out}

    def _do_vector():
        return vector_tool.run(
            vector_query, top_k=vector_top_k,
            use_hyde=use_hyde, use_multi_query=use_multi_query,
            query_type=query_type,
        )

    futures = {}
    with ThreadPoolExecutor(max_workers=2) as executor:
        if strategy in ("graph", "hybrid"):
            futures["graph"] = executor.submit(_do_graph)
        if strategy in ("vector", "hybrid"):
            futures["vector"] = executor.submit(_do_vector)

        for future in as_completed(futures.values()):
            name = "graph" if future is futures.get("graph") else "vector"
            try:
                result = future.result(timeout=30)
                if name == "graph":
                    graph_result = result
                else:
                    vector_result = result
            except Exception as e:
                if name == "graph":
                    graph_result = {"error": str(e)}
                else:
                    vector_result = {"error": str(e)}

    return graph_result, vector_result, cypher


def _run_level3_pipeline(
    question: str,
    agents,
    cfg: AppConfig,
    trace_db: Optional[TraceDB] = None,
) -> Dict[str, Any]:
    """Execute the full Level 3 self-correcting QA pipeline."""
    planner, revision_planner, cypher_agent, graph_tool, vector_tool, answer_agent, verifier = agents
    t_start = time.perf_counter()
    trace: Dict[str, Any] = {
        "question": question,
        "rounds": [],
    }

    # ── Round 1 ──
    print(f"\n{'='*60}\n  Planning query...\n{'='*60}")
    plan = planner.run(question)
    strategy = plan.get("strategy", "hybrid")
    query_type = plan.get("query_type", "general")
    graph_query = plan.get("graph_query", question)
    vector_query = plan.get("vector_query", question)

    print(f"  Strategy: {strategy}  |  Type: {query_type}")
    print(f"  Entities: {plan.get('entities', [])}")

    # Parallel retrieval
    use_enhanced = cfg.profile_name == "accurate"
    print(f"\n  Retrieving (graph + vector in parallel)...")
    graph_result, vector_result, cypher = _parallel_retrieve(
        cypher_agent, graph_tool, vector_tool,
        graph_query, vector_query,
        cfg.vector_top_k, strategy,
        use_hyde=use_enhanced,
        use_multi_query=use_enhanced,
        query_type=query_type,
    )
    print(f"  Graph: {'error' if graph_result and graph_result.get('error') else 'OK'}")
    print(f"  Vector: {len(vector_result.get('chunks', [])) if vector_result else 0} chunks")

    # Answer
    print(f"\n  Synthesizing answer...")
    answer = answer_agent.run_with_evidence(question, graph_result, vector_result)

    # Verify
    print(f"  Verifying...")
    v1 = verifier.run_verification(
        question, plan, cypher, graph_result, vector_result, answer, None,
    )

    round1 = {
        "round": 1,
        "planner": plan,
        "cypher": cypher,
        "graph_result": graph_result,
        "vector_result": vector_result,
        "answer": answer,
        "verifier": v1,
    }
    trace["rounds"].append(round1)

    # ── Self-correcting (if needed) ──
    current_score = v1.get("score", 0)
    current_verifier = v1
    rounds_used = 1

    for rnd in range(2, cfg.max_rounds + 1):
        issues = current_verifier.get("issues_summary", [])
        if not issues:
            print(f"  ✓ No remaining issues. Stopping.")
            break

        print(f"\n{'='*60}\n  Self-correcting — Round {rnd} (score {current_score:.2f})\n{'='*60}")

        corrective_hint = current_verifier.get("corrective_hint", "")
        prev_context = json.dumps({
            "previous_score": current_score,
            "issues_summary": issues,
            "corrective_hint": corrective_hint,
        }, ensure_ascii=False)

        # Revision plan
        rev_input = f"原始问题: {question}\n上一轮规划: {json.dumps(plan, ensure_ascii=False)}\n上一轮 Verifier 反馈: {prev_context}"
        revision = revision_planner.run(rev_input)
        rev_plan = revision.get("revision_plan", [])
        print(f"  Revision plan: {json.dumps(rev_plan, ensure_ascii=False, indent=2)}")

        # Execute revision plan: adjust cypher + re-retrieve as needed
        cypher_actions = [a for a in rev_plan if a.get("agent") == "cypher"]
        if cypher_actions:
            new_graph_query = f"{graph_query}。补充查询: {'; '.join(a.get('target', '') for a in cypher_actions)}"
            new_cypher_out = cypher_agent.run(new_graph_query)
            new_cypher = new_cypher_out.get("cypher", "")
            if new_cypher:
                try:
                    cypher = validate_cypher(new_cypher)
                    graph_result = graph_tool.run(cypher)
                except ValueError as e:
                    graph_result = {"error": str(e)}

        # Vector re-retrieval with refined query (option B: full HyDE + multi-query + RRF)
        vector_actions = [a for a in rev_plan if a.get("agent") == "vector"]
        if vector_actions:
            refined_parts = [a.get("target", "") for a in vector_actions]
            refined_query = f"{vector_query}。补充检索: {'; '.join(refined_parts)}"
            vector_result = vector_tool.run(
                refined_query, top_k=cfg.vector_top_k,
                use_hyde=use_enhanced,
                use_multi_query=use_enhanced,
                query_type=query_type,
            )

        # Re-synthesize answer with corrective hint
        answer_input = answer_agent.build_input(
            question, graph_result, vector_result,
        ) + f"\n\n【修正指令】\n{corrective_hint}"
        answer = answer_agent.run(answer_input)

        # Re-verify
        v_next = verifier.run_verification(
            question, plan, cypher, graph_result, vector_result, answer, current_verifier,
        )

        round_n = {
            "round": rnd,
            "revision_plan": rev_plan,
            "cypher": cypher,
            "graph_result": graph_result,
            "vector_result": vector_result,
            "answer": answer,
            "verifier": v_next,
        }
        trace["rounds"].append(round_n)

        current_score = v_next.get("score", current_score)
        current_verifier = v_next
        rounds_used = rnd

    # ── Finalize trace ──
    total_ms = int((time.perf_counter() - t_start) * 1000)
    final_v = current_verifier
    final_answer = trace["rounds"][-1]["answer"]

    trace.update({
        "strategy": strategy,
        "query_type": query_type,
        "rounds_used": rounds_used,
        "final_score": final_v.get("score"),
        "final_risk": final_v.get("risk", "low"),
        "total_latency_ms": total_ms,
        "final_answer": final_answer.get("answer_text", ""),
        "cypher": cypher,
    })

    if trace_db:
        trace_db.insert(trace)

    # ── Print results ──
    print_trace_summary(trace)

    print(f"\n{'='*60}")
    print(f"  Final Answer:")
    print(f"{'='*60}")
    print(final_answer.get("answer_text", ""))
    print(f"\n  Citations: {len(final_answer.get('citations', []))} claims verified")
    print(f"  Score: {trace['final_score']}  |  Risk: {trace['final_risk']}  |  "
          f"Rounds: {rounds_used}  |  Latency: {total_ms}ms")

    return trace


def _run_v1(question: str):
    """Run the legacy V1 pipeline."""
    sys.path.insert(0, str(ROOT / "scripts"))
    from multi_agent_hybrid_qa import run_hybrid_qa as v1_run
    v1_run(question)


def main():
    parser = argparse.ArgumentParser(description="Graph RAG QA — Level 3 multi-agent system")
    parser.add_argument("question", nargs="?", help="Question to answer")
    parser.add_argument("--mode", choices=["v1", "v2"], default="v2", help="QA pipeline version")
    parser.add_argument("--profile", choices=["fast", "accurate"], default=None,
                       help="Profile preset (overrides config)")
    parser.add_argument("--interactive", "-i", action="store_true", help="Interactive Q&A mode")
    parser.add_argument("--stats", action="store_true", help="Show trace DB statistics")
    args = parser.parse_args()

    cfg = AppConfig.load()

    # Profile overrides
    if args.profile == "fast":
        cfg.profile_name = "fast"
        cfg.max_rounds = 1
        cfg.qa_model.model = "deepseek-chat"  # Flash
        print("[fast profile] single round, no self-correcting")
    elif args.profile == "accurate":
        cfg.profile_name = "accurate"
        cfg.max_rounds = 2
        print("[accurate profile] up to 2 rounds, full verification")

    # Stats mode
    if args.stats:
        trace_db = TraceDB(cfg.resolved_trace_db_path)
        print_db_summary(trace_db)
        return

    # Interactive mode
    if args.interactive:
        trace_db = TraceDB(cfg.resolved_trace_db_path)
        print("Level 3 Graph RAG — Interactive Q&A")
        print("Type 'quit' to exit, 'stats' for trace summary\n")
        while True:
            q = input("> ").strip()
            if not q:
                continue
            if q.lower() == "quit":
                break
            if q.lower() == "stats":
                print_db_summary(trace_db)
                continue
            if args.mode == "v1":
                _run_v1(q)
            else:
                qa_client = _build_clients(cfg)
                agents = _build_agents(qa_client, cfg)
                _run_level3_pipeline(q, agents, cfg, trace_db)
        return

    # Single question mode
    if not args.question:
        parser.print_help()
        return

    if args.mode == "v1":
        _run_v1(args.question)
        return

    # V2: Level 3 pipeline
    qa_client = _build_clients(cfg)
    agents = _build_agents(qa_client, cfg)
    trace_db = TraceDB(cfg.resolved_trace_db_path)
    _run_level3_pipeline(args.question, agents, cfg, trace_db)

    # Show DB summary
    print_db_summary(trace_db)


if __name__ == "__main__":
    main()
