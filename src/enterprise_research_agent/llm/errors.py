"""Typed error hierarchy for provider-agnostic LLM calls."""


class LLMError(Exception):
    """Base exception for all LLM client errors."""


class LLMConfigurationError(LLMError):
    """Raised when an LLM provider is misconfigured or missing required credentials."""


class LLMProviderDependencyError(LLMError):
    """Raised when an optional provider SDK is not installed."""


class LLMStructuredOutputError(LLMError):
    """Raised when a model response fails to match the requested Pydantic schema."""


class LLMOutputTruncatedError(LLMStructuredOutputError):
    """Raised when a model stopped early due to hitting max_tokens."""


class LLMProviderError(LLMError):
    """Raised when an upstream LLM provider call fails (4xx/5xx/network)."""

    def __init__(
        self,
        message: str,
        *,
        provider: str | None = None,
        status_code: int | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.provider = provider
        self.status_code = status_code
        self.retryable = retryable


class LLMTimeoutError(LLMProviderError):
    """Raised when an upstream LLM provider call times out."""

    def __init__(self, message: str, *, provider: str | None = None) -> None:
        super().__init__(message, provider=provider, status_code=504, retryable=True)
