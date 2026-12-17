"""Unit tests for LLMClient protocol, MockLLM, provider adapters, and factory."""

import builtins
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import BaseModel, SecretStr

from enterprise_research_agent.config import Settings
from enterprise_research_agent.llm import (
    AnthropicLLM,
    LLMClient,
    LLMConfigurationError,
    LLMProviderDependencyError,
    LLMStructuredOutputError,
    MockLLM,
    OpenAICompatibleLLM,
    create_llm_client,
)
from enterprise_research_agent.schemas import LLMMessage, ResearchPlan, ResearchReport


class _CustomSchema(BaseModel):
    label: str
    score: int


async def test_mock_llm_conforms_to_protocol_and_generates_text() -> None:
    llm = MockLLM(text_responses=["Custom canned answer"])
    assert isinstance(llm, LLMClient)

    first = await llm.generate_text([LLMMessage(role="user", content="Hello")])
    assert first.content == "Custom canned answer"
    assert first.usage.total_tokens > 0

    second = await llm.generate_text([LLMMessage(role="user", content="Fallback query")])
    assert "Fallback query" in second.content


async def test_mock_llm_routes_multisource_spanish_and_english_queries() -> None:
    llm = MockLLM()
    plan_res = await llm.generate_structured(
        [
            LLMMessage(
                role="user",
                content=(
                    "Compara nuestras ventas por región con las tendencias del mercado europeo "
                    "usando nuestros documentos internos."
                ),
            )
        ],
        ResearchPlan,
    )

    assert plan_res.parsed.tools == ["sql_query", "web_search", "rag"]
    assert set(plan_res.parsed.sub_queries) == {"sql_query", "web_search", "rag"}
    assert plan_res.usage.provider == "mock"

    fallback_res = await llm.generate_structured(
        [LLMMessage(role="user", content="Explain quantum annealing briefly.")],
        ResearchPlan,
    )
    assert fallback_res.parsed.tools == ["rag", "web_search"]


async def test_mock_llm_generates_grounded_report_and_supports_custom_schema() -> None:
    custom = _CustomSchema(label="safe", score=95)
    llm = MockLLM(structured_responses={_CustomSchema: custom})

    report_res = await llm.generate_structured(
        [
            LLMMessage(role="system", content="Context includes [E1] and [E2]."),
            LLMMessage(role="user", content="Summarize findings from E1 and E2."),
        ],
        ResearchReport,
    )
    assert report_res.parsed.cited_evidence_ids == ["E1", "E2"]
    assert len(report_res.parsed.key_findings) == 2

    custom_res = await llm.generate_structured(
        [LLMMessage(role="user", content="Classify")],
        _CustomSchema,
    )
    assert custom_res.parsed == custom

    plain_llm = MockLLM()
    with pytest.raises(LLMStructuredOutputError):
        await plain_llm.generate_structured(
            [LLMMessage(role="user", content="Unsupported")],
            _CustomSchema,
        )


async def test_anthropic_adapter_splits_system_and_parses_forced_tool_use() -> None:
    captured_calls: list[dict[str, Any]] = []

    class _FakeAnthropicMessages:
        async def create(self, **kwargs: Any) -> Any:
            captured_calls.append(kwargs)
            if "tools" in kwargs:
                return SimpleNamespace(
                    content=[
                        SimpleNamespace(
                            type="tool_use",
                            name="emit_ResearchPlan",
                            input={
                                "query": "Check CRM and sales",
                                "tools": ["sql_query", "mcp"],
                                "sub_queries": {"sql_query": "sales", "mcp": "crm"},
                                "reasoning": "Needs DB and CRM.",
                            },
                        )
                    ],
                    usage=SimpleNamespace(input_tokens=50, output_tokens=25),
                )
            return SimpleNamespace(
                content=[SimpleNamespace(type="text", text="Anthropic answer")],
                usage=SimpleNamespace(input_tokens=30, output_tokens=15),
            )

    fake_sdk = SimpleNamespace(messages=_FakeAnthropicMessages())
    llm = AnthropicLLM(model="claude-sonnet-4-6", client=fake_sdk)
    assert isinstance(llm, LLMClient)

    text_res = await llm.generate_text(
        [
            LLMMessage(role="system", content="Be concise."),
            LLMMessage(role="user", content="Hi"),
        ]
    )
    assert text_res.content == "Anthropic answer"
    assert text_res.usage.total_tokens == 45
    assert captured_calls[0]["system"] == "Be concise."
    assert captured_calls[0]["messages"] == [{"role": "user", "content": "Hi"}]

    plan_res = await llm.generate_structured(
        [LLMMessage(role="user", content="Check CRM and sales")],
        ResearchPlan,
    )
    assert plan_res.parsed.tools == ["sql_query", "mcp"]
    assert captured_calls[1]["tool_choice"] == {"type": "tool", "name": "emit_ResearchPlan"}


async def test_anthropic_adapter_raises_on_missing_tool_or_invalid_payload() -> None:
    class _MissingToolMessages:
        async def create(self, **kwargs: Any) -> Any:
            del kwargs
            return SimpleNamespace(
                content=[SimpleNamespace(type="text", text="No tool called")],
                usage=SimpleNamespace(input_tokens=10, output_tokens=5),
            )

    llm_missing = AnthropicLLM(client=SimpleNamespace(messages=_MissingToolMessages()))
    with pytest.raises(LLMStructuredOutputError, match="emit_ResearchPlan"):
        await llm_missing.generate_structured(
            [LLMMessage(role="user", content="Plan")],
            ResearchPlan,
        )

    class _BadPayloadMessages:
        async def create(self, **kwargs: Any) -> Any:
            del kwargs
            return SimpleNamespace(
                content=[
                    SimpleNamespace(
                        type="tool_use",
                        name="emit_ResearchPlan",
                        input={"query": "Bad", "tools": [], "reasoning": "empty"},
                    )
                ],
                usage=SimpleNamespace(input_tokens=10, output_tokens=5),
            )

    llm_bad = AnthropicLLM(client=SimpleNamespace(messages=_BadPayloadMessages()))
    with pytest.raises(LLMStructuredOutputError, match="failed ResearchPlan validation"):
        await llm_bad.generate_structured(
            [LLMMessage(role="user", content="Plan")],
            ResearchPlan,
        )


async def test_openai_compatible_adapter_handles_text_structured_and_errors() -> None:
    captured_calls: list[dict[str, Any]] = []

    class _FakeCompletions:
        async def create(self, **kwargs: Any) -> Any:
            captured_calls.append(kwargs)
            if "response_format" in kwargs:
                content = (
                    '{"query":"EU trends","tools":["web_search"],'
                    '"sub_queries":{"web_search":"EU AI"},"reasoning":"Public data"}'
                )
            else:
                content = "OpenAI answer"
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
                usage=SimpleNamespace(prompt_tokens=40, completion_tokens=20),
            )

    fake_sdk = SimpleNamespace(chat=SimpleNamespace(completions=_FakeCompletions()))
    llm = OpenAICompatibleLLM(provider="openai", model="gpt-4o-mini", client=fake_sdk)
    assert isinstance(llm, LLMClient)

    text_res = await llm.generate_text([LLMMessage(role="user", content="Hello")])
    assert text_res.content == "OpenAI answer"
    assert text_res.usage.total_tokens == 60

    plan_res = await llm.generate_structured(
        [LLMMessage(role="user", content="EU trends")],
        ResearchPlan,
    )
    assert plan_res.parsed.tools == ["web_search"]
    assert captured_calls[1]["response_format"]["type"] == "json_schema"

    class _InvalidJsonCompletions:
        async def create(self, **kwargs: Any) -> Any:
            del kwargs
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="not-json"))],
                usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5),
            )

    bad_llm = OpenAICompatibleLLM(
        client=SimpleNamespace(chat=SimpleNamespace(completions=_InvalidJsonCompletions()))
    )
    with pytest.raises(LLMStructuredOutputError, match="failed ResearchPlan validation"):
        await bad_llm.generate_structured(
            [LLMMessage(role="user", content="Broken")],
            ResearchPlan,
        )


def test_adapter_config_and_optional_dependency_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(LLMConfigurationError):
        AnthropicLLM(api_key=None)

    with pytest.raises(LLMConfigurationError):
        OpenAICompatibleLLM(provider="openai", api_key=None)

    real_import = builtins.__import__

    def _block_sdks(name: str, *args: Any, **kwargs: Any) -> Any:
        if name in {"anthropic", "openai"}:
            raise ImportError(f"blocked {name}")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _block_sdks)

    with pytest.raises(LLMProviderDependencyError, match="uv sync --extra anthropic"):
        AnthropicLLM(api_key="sk-ant-test")

    with pytest.raises(LLMProviderDependencyError, match="uv sync --extra openai"):
        OpenAICompatibleLLM(provider="ollama", model="llama3.2")


def test_create_llm_client_factory(monkeypatch: pytest.MonkeyPatch) -> None:
    mock_client = create_llm_client(Settings(llm_provider="mock", llm_model="mock-v1"))
    assert isinstance(mock_client, MockLLM)
    assert mock_client.model == "mock-v1"

    real_import = builtins.__import__

    def _block_sdks(name: str, *args: Any, **kwargs: Any) -> Any:
        if name in {"anthropic", "openai"}:
            raise ImportError(f"blocked {name}")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _block_sdks)

    with pytest.raises(LLMProviderDependencyError, match="anthropic"):
        create_llm_client(
            Settings(llm_provider="anthropic", anthropic_api_key=SecretStr("sk-ant-test"))
        )

    with pytest.raises(LLMProviderDependencyError, match="openai"):
        create_llm_client(
            Settings(llm_provider="openai", openai_api_key=SecretStr("sk-openai-test"))
        )

    with pytest.raises(LLMProviderDependencyError, match="openai"):
        create_llm_client(Settings(llm_provider="ollama", llm_model="llama3.2"))
