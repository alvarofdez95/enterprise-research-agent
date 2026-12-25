"""Unit tests for the CLI entry point."""

import json
from pathlib import Path

import pytest

from enterprise_research_agent import __version__
from enterprise_research_agent.cli import main
from enterprise_research_agent.config import get_settings


@pytest.fixture(autouse=True)
def clean_cli_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Isolate CLI tests from local .env files and cached settings."""
    monkeypatch.chdir(tmp_path)
    for key in (
        "LLM_PROVIDER",
        "ANTHROPIC_API_KEY",
        "WEB_SEARCH_PROVIDER",
        "RETRIEVER_BACKEND",
        "MAX_AGENT_STEPS",
        "MAX_TOOLS_PER_QUERY",
        "MAX_TOKENS_BUDGET",
    ):
        monkeypatch.delenv(key, raising=False)
    get_settings.cache_clear()


def test_cli_check_config_outputs_valid_json_without_secrets(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    secret = "sk-ant-do-not-print"
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")
    monkeypatch.setenv("ANTHROPIC_API_KEY", secret)

    exit_code = main(["--check-config"])
    captured = capsys.readouterr()

    assert exit_code == 0
    assert secret not in captured.out
    payload = json.loads(captured.out)
    assert payload["llm_provider"] == "anthropic"
    assert payload["credentials_configured"]["anthropic_api_key"] is True


def test_cli_check_config_returns_nonzero_on_invalid_config(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")

    exit_code = main(["--check-config"])
    captured = capsys.readouterr()

    assert exit_code == 1
    assert "ANTHROPIC_API_KEY" in captured.out


def test_cli_version_exits_cleanly(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc_info:
        main(["--version"])

    assert exc_info.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_cli_without_args_prints_help(capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = main([])

    assert exit_code == 0
    assert "usage: enterprise-research-agent" in capsys.readouterr().out


def test_cli_runs_research_query_in_markdown_and_json_modes(
    capsys: pytest.CaptureFixture[str],
) -> None:
    md_code = main(["Compara ventas con tendencias del mercado europeo"])
    md_out = capsys.readouterr().out
    assert md_code == 0
    assert "# Research Report:" in md_out
    assert "## Sources" in md_out
    assert "EU AI Act Art. 50" in md_out

    json_code = main(
        ["Compara ventas con documentos internos", "--json", "--tenant-id", "tenant-1"]
    )
    json_out = capsys.readouterr().out
    assert json_code == 0
    payload = json.loads(json_out)
    assert payload["citation_validation"]["is_valid"] is True
    assert payload["plan"]["tools"] == ["sql_query", "rag"]
    assert all(item["tenant_id"] in {None, "tenant-1"} for item in payload["evidence"])
    assert payload["audit_trail"]


def test_cli_returns_exit_code_2_when_budget_exceeded(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("MAX_TOKENS_BUDGET", "500")
    get_settings.cache_clear()

    long_query = "Compara ventas con documentos internos " + ("analisis " * 220)
    exit_code = main([long_query, "--audit-logs"])
    out = capsys.readouterr().out
    assert exit_code == 2
    assert "Budget exceeded" in out


def test_cli_returns_exit_code_1_when_max_agent_steps_below_pipeline_minimum(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("MAX_AGENT_STEPS", "2")
    get_settings.cache_clear()

    exit_code = main(["Compara ventas con documentos internos"])
    out = capsys.readouterr().out
    assert exit_code == 1
    assert "MAX_AGENT_STEPS" in out
