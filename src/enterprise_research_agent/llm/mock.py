"""Deterministic offline LLM implementation for local demos and fast tests."""

import re
from collections.abc import Mapping, Sequence
from typing import TypeVar

from pydantic import BaseModel

from enterprise_research_agent.llm.errors import LLMStructuredOutputError
from enterprise_research_agent.schemas.llm import LLMMessage, LLMUsage, StructuredResult, TextResult
from enterprise_research_agent.schemas.research import (
    Citation,
    ResearchPlan,
    ResearchReport,
    ToolName,
)

TModel = TypeVar("TModel", bound=BaseModel)

_EVIDENCE_REF_RE = re.compile(r"\b(E[1-9]\d*)\b")
_EVIDENCE_TAG_RE = re.compile(r'<evidence\s+id="(E[1-9]\d*)"')

_ROUTING_RULES: tuple[tuple[ToolName, tuple[str, ...]], ...] = (
    (
        "sql_query",
        (
            "sql",
            "sales",
            "ventas",
            "revenue",
            "facturacion",
            "facturación",
            "region",
            "región",
            "database",
            "base de datos",
            "kpi",
            "metric",
            "métrica",
            "quarter",
            "trimestre",
        ),
    ),
    (
        "web_search",
        (
            "web",
            "market",
            "mercado",
            "trend",
            "tendencia",
            "news",
            "noticias",
            "competitor",
            "competencia",
            "europe",
            "europa",
            "external",
            "externo",
            "latest",
            "actual",
        ),
    ),
    (
        "rag",
        (
            "rag",
            "doc",
            "document",
            "documento",
            "policy",
            "política",
            "politica",
            "manual",
            "internal",
            "interno",
            "interna",
            "report",
            "informe",
            "handbook",
            "cause",
            "causa",
        ),
    ),
    (
        "mcp",
        (
            "mcp",
            "crm",
            "ticket",
            "erp",
            "salesforce",
            "hubspot",
            "odoo",
            "customer",
            "cliente",
            "account",
            "cuenta",
        ),
    ),
)


def _estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def _extract_last_user_message(messages: Sequence[LLMMessage]) -> str:
    for msg in reversed(messages):
        if msg.role == "user":
            return msg.content
    return messages[-1].content if messages else ""


class MockLLM:
    """Deterministic offline LLM backend that requires no API keys or network calls."""

    def __init__(
        self,
        *,
        model: str = "mock-research-v1",
        text_responses: Sequence[str] | None = None,
        structured_responses: Mapping[type[BaseModel], BaseModel] | None = None,
    ) -> None:
        self.provider = "mock"
        self.model = model
        self._text_queue = list(text_responses or [])
        self._structured_map: dict[type[BaseModel], BaseModel] = dict(structured_responses or {})

    async def generate_text(
        self,
        messages: Sequence[LLMMessage],
        *,
        temperature: float = 0.0,
        max_tokens: int = 1024,
    ) -> TextResult:
        del temperature, max_tokens
        prompt_text = "\n".join(m.content for m in messages)
        if self._text_queue:
            output = self._text_queue.pop(0)
        else:
            user_prompt = _extract_last_user_message(messages)
            output = f"[mock response] Processed query: {user_prompt}"

        usage = LLMUsage(
            input_tokens=_estimate_tokens(prompt_text),
            output_tokens=_estimate_tokens(output),
            provider=self.provider,
            model=self.model,
        )
        return TextResult(content=output, usage=usage)

    async def generate_structured(
        self,
        messages: Sequence[LLMMessage],
        schema: type[TModel],
        *,
        temperature: float = 0.0,
        max_tokens: int = 1024,
    ) -> StructuredResult[TModel]:
        del temperature, max_tokens
        prompt_text = "\n".join(m.content for m in messages)
        parsed: BaseModel

        if schema in self._structured_map:
            parsed = self._structured_map[schema]
        elif schema is ResearchPlan:
            parsed = self._build_heuristic_plan(_extract_last_user_message(messages))
        elif schema is ResearchReport:
            parsed = self._build_deterministic_report(messages)
        else:
            raise LLMStructuredOutputError(
                f"MockLLM has no canned or built-in handler for schema {schema.__name__}."
            )

        validated = schema.model_validate(parsed.model_dump())
        raw_text = validated.model_dump_json()
        usage = LLMUsage(
            input_tokens=_estimate_tokens(prompt_text),
            output_tokens=_estimate_tokens(raw_text),
            provider=self.provider,
            model=self.model,
        )
        return StructuredResult[TModel](parsed=validated, usage=usage, raw_text=raw_text)

    @staticmethod
    def _build_heuristic_plan(query: str) -> ResearchPlan:
        normalized = query.lower()
        selected: list[ToolName] = []
        for tool, keywords in _ROUTING_RULES:
            if any(keyword in normalized for keyword in keywords):
                selected.append(tool)

        if not selected:
            selected = ["rag", "web_search"]

        sub_queries: dict[ToolName, str] = {tool: query for tool in selected}
        reasoning = (
            f"Deterministic offline routing selected {', '.join(selected)} "
            f"based on query domain terms."
        )
        return ResearchPlan(
            query=query or "general research query",
            tools=selected,
            sub_queries=sub_queries,
            reasoning=reasoning,
        )

    @staticmethod
    def _extract_research_question(user_message: str) -> str:
        match = re.search(
            r"Research question:\s*\n(.+?)(?:\n\nRetrieved evidence:|\Z)",
            user_message,
            flags=re.DOTALL,
        )
        if match:
            return match.group(1).strip()
        return user_message.strip() or "general research query"

    @staticmethod
    def _build_deterministic_report(messages: Sequence[LLMMessage]) -> ResearchReport:
        raw_user_message = _extract_last_user_message(messages)
        user_query = MockLLM._extract_research_question(raw_user_message)
        all_text = "\n".join(m.content for m in messages)
        if "<evidence_set" in all_text:
            found_ids = list(dict.fromkeys(_EVIDENCE_TAG_RE.findall(all_text)))
        else:
            found_ids = list(dict.fromkeys(_EVIDENCE_REF_RE.findall(all_text)))

        findings = [
            Citation(
                evidence_id=evidence_id,
                claim=f"Key evidence from {evidence_id} supports the offline synthesis.",
            )
            for evidence_id in found_ids
        ]

        summary_suffix = (
            f" Grounded in {', '.join(f'[{eid}]' for eid in found_ids)}."
            if found_ids
            else " No external evidence IDs were supplied in the prompt."
        )
        return ResearchReport(
            query=user_query,
            executive_summary=f"Offline synthesis completed for query.{summary_suffix}",
            key_findings=findings,
            analysis=(f"Deterministic mock analysis generated for '{user_query}'.{summary_suffix}"),
            limitations=[
                "Generated by MockLLM in offline mode; enable a live LLM for deep synthesis."
            ],
            cited_evidence_ids=found_ids,
        )
