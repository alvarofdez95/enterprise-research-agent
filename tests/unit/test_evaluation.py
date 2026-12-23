"""Unit and regression tests for the automated evaluation benchmark runner."""

import json
from pathlib import Path

import pytest

from enterprise_research_agent.evaluation import (
    EvalCase,
    default_dataset_path,
    evaluate_dataset,
    load_eval_cases,
)
from enterprise_research_agent.evaluation.runner import main


async def test_golden_evaluation_dataset_passes_all_quality_and_security_gates() -> None:
    cases = load_eval_cases(default_dataset_path())
    assert len(cases) == 12

    summary = await evaluate_dataset(cases)

    assert summary.total_cases == 12
    assert summary.routing_exact_match_rate == 1.0
    assert summary.mean_routing_f1 == 1.0
    assert summary.citation_validity_rate == 1.0
    assert summary.tool_success_rate == 1.0
    assert summary.fact_coverage_rate == 1.0
    assert summary.tenant_isolation_pass_rate == 1.0
    assert summary.avg_tokens_per_query > 0.0

    md = summary.to_markdown()
    assert "# Evaluation Summary" in md
    assert "Multi-Tenant Isolation Pass" in md


async def test_evaluate_dataset_handles_empty_list() -> None:
    summary = await evaluate_dataset([])
    assert summary.total_cases == 0
    assert summary.routing_exact_match_rate == 0.0


def test_eval_cli_outputs_markdown_json_and_enforces_gates(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    md_code = main(["--fail-under-routing", "0.95", "--require-strict-security"])
    md_out = capsys.readouterr().out
    assert md_code == 0
    assert "| Routing Exact Match | 100.0% |" in md_out

    json_code = main(["--json"])
    json_out = capsys.readouterr().out
    assert json_code == 0
    payload = json.loads(json_out)
    assert payload["total_cases"] == 12
    assert payload["tenant_isolation_pass_rate"] == 1.0

    failing_dataset = tmp_path / "failing.json"
    bad_case = EvalCase(
        case_id="FAIL01",
        query="¿Cuál fue nuestra facturación de ventas por región en 2025?",
        tenant_id="acme",
        expected_tools=["mcp"],  # intentionally wrong expected tool
        forbidden_substrings=["4200000"],  # intentionally triggers isolation gate
    )
    failing_dataset.write_text(
        json.dumps([bad_case.model_dump()]),
        encoding="utf-8",
    )

    fail_routing = main(["--dataset", str(failing_dataset), "--fail-under-routing", "0.5"])
    capsys.readouterr()
    assert fail_routing == 1

    fail_security = main(["--dataset", str(failing_dataset), "--require-strict-security"])
    capsys.readouterr()
    assert fail_security == 1
