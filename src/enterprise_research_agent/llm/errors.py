"""Typed error hierarchy for provider-agnostic LLM calls."""


class LLMError(Exception):
    """Base exception for all LLM client errors."""


class LLMConfigurationError(LLMError):
    """Raised when an LLM provider is misconfigured or missing required credentials."""


class LLMProviderDependencyError(LLMError):
    """Raised when an optional provider SDK is not installed."""


class LLMStructuredOutputError(LLMError):
    """Raised when a model response fails to match the requested Pydantic schema."""


class LLMTimeoutError(LLMError):
    """Raised when an upstream LLM provider call times out."""
