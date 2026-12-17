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
    for key in ("LLM_PROVIDER", "ANTHROPIC_API_KEY", "WEB_SEARCH_PROVIDER", "RETRIEVER_BACKEND"):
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
