"""Configurable LLM token pricing table and per-run USD cost estimation."""

import json
from collections.abc import Mapping, Sequence

from enterprise_research_agent.schemas.llm import LLMUsage

PricingRates = tuple[float, float]  # (input_usd_per_1m, output_usd_per_1m)

# Default approximate USD rates per 1M tokens (input_usd, output_usd).
DEFAULT_MODEL_PRICING_PER_1M_USD: tuple[tuple[str, PricingRates], ...] = (
    ("claude-sonnet-4", (3.0, 15.0)),
    ("claude-3-5-sonnet", (3.0, 15.0)),
    ("claude-haiku-4", (1.0, 5.0)),
    ("claude-3-5-haiku", (0.8, 4.0)),
    ("claude-opus-4", (15.0, 75.0)),
    ("gpt-4o-mini", (0.15, 0.60)),
    ("gpt-4o", (2.50, 10.0)),
    ("gpt-4.1-mini", (0.40, 1.60)),
    ("gpt-4.1", (2.00, 8.00)),
)
DEFAULT_FALLBACK_PRICING_PER_1M_USD: PricingRates = (3.0, 15.0)


def parse_model_pricing_json(raw_json: str | None) -> dict[str, PricingRates]:
    """Parse MODEL_PRICING_JSON into normalized {model_prefix_lower: (input_usd, output_usd)}."""
    if not raw_json or not raw_json.strip():
        return {}

    try:
        parsed = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        raise ValueError("MODEL_PRICING_JSON must be valid JSON.") from exc

    if not isinstance(parsed, dict):
        raise ValueError("MODEL_PRICING_JSON must be a JSON object mapping model names to rates.")

    overrides: dict[str, PricingRates] = {}
    for raw_model, spec in parsed.items():
        if not isinstance(raw_model, str) or not raw_model.strip():
            raise ValueError("Model key in MODEL_PRICING_JSON must be a non-empty string.")
        if not isinstance(spec, dict):
            raise ValueError(
                f"Pricing spec for {raw_model!r} must be an object with 'input' and 'output' rates."
            )
        raw_in = spec.get("input")
        raw_out = spec.get("output")
        if (
            not isinstance(raw_in, (int, float))
            or isinstance(raw_in, bool)
            or not isinstance(raw_out, (int, float))
            or isinstance(raw_out, bool)
            or raw_in < 0.0
            or raw_out < 0.0
        ):
            raise ValueError(
                f"Pricing rates for {raw_model!r} must have non-negative 'input' and 'output'."
            )
        overrides[raw_model.strip().lower()] = (float(raw_in), float(raw_out))

    return overrides


def resolve_model_pricing(
    *,
    provider: str,
    model: str,
    pricing_overrides: Mapping[str, PricingRates] | None = None,
) -> PricingRates:
    """Resolve (input_usd_per_1m, output_usd_per_1m) for a provider/model pair."""
    if provider == "mock":
        return (0.0, 0.0)

    normalized_model = model.strip().lower()
    if pricing_overrides:
        if normalized_model in pricing_overrides:
            return pricing_overrides[normalized_model]
        for prefix, rates in sorted(
            pricing_overrides.items(), key=lambda pair: len(pair[0]), reverse=True
        ):
            if normalized_model.startswith(prefix):
                return rates

    for prefix, rates in DEFAULT_MODEL_PRICING_PER_1M_USD:
        if normalized_model.startswith(prefix):
            return rates

    if provider == "ollama":
        return (0.0, 0.0)

    return DEFAULT_FALLBACK_PRICING_PER_1M_USD


def estimate_token_cost_usd(
    *,
    provider: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
    pricing_overrides: Mapping[str, PricingRates] | None = None,
) -> float:
    """Estimate USD token cost for a single LLM call using built-in or overridden rates."""
    if input_tokens <= 0 and output_tokens <= 0:
        return 0.0
    in_rate, out_rate = resolve_model_pricing(
        provider=provider,
        model=model,
        pricing_overrides=pricing_overrides,
    )
    cost = (max(0, input_tokens) / 1_000_000.0) * in_rate + (
        max(0, output_tokens) / 1_000_000.0
    ) * out_rate
    return round(cost, 6)


def estimate_usage_cost_usd(
    usage_entries: Sequence[LLMUsage],
    *,
    pricing_overrides: Mapping[str, PricingRates] | None = None,
) -> float:
    """Sum estimated USD cost across all LLMUsage entries from a research run."""
    total = sum(
        estimate_token_cost_usd(
            provider=entry.provider,
            model=entry.model,
            input_tokens=entry.input_tokens,
            output_tokens=entry.output_tokens,
            pricing_overrides=pricing_overrides,
        )
        for entry in usage_entries
    )
    return round(total, 6)
