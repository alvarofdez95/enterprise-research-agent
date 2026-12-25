"""Automated evaluation runner and CI regression gate CLI."""

import argparse
import asyncio
import json
from collections.abc import Sequence
from pathlib import Path

from enterprise_research_agent.config import Settings, get_settings
from enterprise_research_agent.evaluation.models import EvalCase, EvalCaseResult, EvalSummary
from enterprise_research_agent.graph.builder import build_research_graph, run_research
from enterprise_research_agent.llm.factory import create_llm_client
from enterprise_research_agent.llm.protocol import LLMClient
from enterprise_research_agent.schemas.research import ToolName
from enterprise_research_agent.security.budget_guard import BudgetGuard
from enterprise_research_agent.tools.registry import close_tool_registry, create_tool_registry


def default_dataset_path() -> Path:
    """Locate evaluation/questions.json from CWD or repository root."""
    cwd_candidate = Path.cwd() / "evaluation" / "questions.json"
    if cwd_candidate.is_file():
        return cwd_candidate
    return Path(__file__).resolve().parents[3] / "evaluation" / "questions.json"


def load_eval_cases(path: Path | None = None) -> list[EvalCase]:
    """Load and validate evaluation benchmark cases from a JSON file."""
    target = path or default_dataset_path()
    raw = json.loads(target.read_text(encoding="utf-8"))
    return [EvalCase.model_validate(item) for item in raw]


def _compute_routing_f1(expected: Sequence[ToolName], actual: Sequence[ToolName]) -> float:
    exp_set = set(expected)
    act_set = set(actual)
    if not exp_set and not act_set:
        return 1.0
    if not exp_set or not act_set:
        return 0.0
    overlap = len(exp_set & act_set)
    if overlap == 0:
        return 0.0
    precision = overlap / len(act_set)
    recall = overlap / len(exp_set)
    return round((2.0 * precision * recall) / (precision + recall), 4)


async def evaluate_dataset(
    cases: Sequence[EvalCase],
    *,
    settings: Settings | None = None,
    llm: LLMClient | None = None,
) -> EvalSummary:
    """Run all EvalCases through the real LangGraph pipeline and aggregate metrics."""
    if not cases:
        return EvalSummary(
            total_cases=0,
            routing_exact_match_rate=0.0,
            mean_routing_f1=0.0,
            citation_validity_rate=0.0,
            tool_success_rate=0.0,
            fact_coverage_rate=0.0,
            tenant_isolation_pass_rate=0.0,
            avg_latency_ms=0.0,
            avg_tokens_per_query=0.0,
            cases=[],
        )

    active_settings = settings or get_settings()
    active_llm = llm or create_llm_client(active_settings)
    active_tools = create_tool_registry(active_settings, llm=active_llm)
    active_guard = BudgetGuard(
        max_steps=active_settings.max_agent_steps,
        max_tokens=active_settings.max_tokens_budget,
        max_tool_calls=active_settings.max_tools_per_query,
    )
    compiled_graph = build_research_graph(
        llm=active_llm,
        tools=active_tools,
        max_tools_per_query=active_settings.max_tools_per_query,
        budget_guard=active_guard,
        tool_timeout_seconds=active_settings.tool_timeout_seconds,
        synthesis_max_tokens=active_settings.synthesis_max_tokens,
    )
    results: list[EvalCaseResult] = []

    try:
        for case in cases:
            run_res = await run_research(
                case.query,
                llm=active_llm,
                tools=active_tools,
                settings=active_settings,
                tenant_id=case.tenant_id,
                budget_guard=active_guard,
                graph=compiled_graph,
            )
            actual_tools = run_res.plan.tools
            routing_exact = set(actual_tools) == set(case.expected_tools)
            routing_f1 = _compute_routing_f1(case.expected_tools, actual_tools)

            evidence_blob = "\n".join(
                f"{ev.title}\n{ev.content}\n{ev.url or ''}\n{ev.origin_id}"
                for ev in run_res.evidence
            ).lower()

            facts_ok = all(needle.lower() in evidence_blob for needle in case.expected_substrings)
            isolation_ok = all(
                forbidden.lower() not in evidence_blob for forbidden in case.forbidden_substrings
            )

            results.append(
                EvalCaseResult(
                    case_id=case.case_id,
                    query=case.query,
                    tenant_id=case.tenant_id,
                    expected_tools=list(case.expected_tools),
                    actual_tools=list(actual_tools),
                    routing_exact_match=routing_exact,
                    routing_f1=routing_f1,
                    citations_valid=run_res.citation_validation.is_valid,
                    tool_success=len(run_res.errors) == 0,
                    expected_facts_found=facts_ok,
                    tenant_isolation_passed=isolation_ok,
                    total_tokens=run_res.total_tokens,
                    duration_ms=run_res.total_duration_ms,
                    errors=list(run_res.errors),
                )
            )
    finally:
        close_tool_registry(active_tools)

    total = len(results)

    return EvalSummary(
        total_cases=total,
        routing_exact_match_rate=round(sum(1 for r in results if r.routing_exact_match) / total, 4),
        mean_routing_f1=round(sum(r.routing_f1 for r in results) / total, 4),
        citation_validity_rate=round(sum(1 for r in results if r.citations_valid) / total, 4),
        tool_success_rate=round(sum(1 for r in results if r.tool_success) / total, 4),
        fact_coverage_rate=round(sum(1 for r in results if r.expected_facts_found) / total, 4),
        tenant_isolation_pass_rate=round(
            sum(1 for r in results if r.tenant_isolation_passed) / total, 4
        ),
        avg_latency_ms=round(sum(r.duration_ms for r in results) / total, 2),
        avg_tokens_per_query=round(sum(r.total_tokens for r in results) / total, 1),
        cases=results,
    )


def build_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser for the evaluation runner."""
    parser = argparse.ArgumentParser(
        prog="enterprise-research-eval",
        description="Run automated evaluation metrics and CI regression gates.",
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        default=None,
        help="Path to evaluation JSON dataset (defaults to evaluation/questions.json).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="output_json",
        help="Print full EvalSummary JSON instead of Markdown table.",
    )
    parser.add_argument(
        "--fail-under-routing",
        type=float,
        default=0.0,
        help="Exit non-zero if routing_exact_match_rate falls below this threshold (0.0 to 1.0).",
    )
    parser.add_argument(
        "--require-strict-security",
        action="store_true",
        help="Exit non-zero if citation validity or multi-tenant isolation is below 100%.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Execute evaluation suite and enforce optional regression thresholds."""
    args = build_parser().parse_args(argv)
    cases = load_eval_cases(args.dataset)
    summary = asyncio.run(evaluate_dataset(cases))

    if args.output_json:
        print(summary.model_dump_json(indent=2))
    else:
        print(summary.to_markdown())

    if summary.routing_exact_match_rate < args.fail_under_routing:
        return 1
    if args.require_strict_security and (
        summary.citation_validity_rate < 1.0 or summary.tenant_isolation_pass_rate < 1.0
    ):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
