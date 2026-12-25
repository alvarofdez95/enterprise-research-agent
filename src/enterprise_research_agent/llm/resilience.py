"""Retry with exponential backoff and timeout guardrails for upstream LLM calls."""

import asyncio
from collections.abc import Awaitable, Callable

import httpx

from enterprise_research_agent.llm.errors import LLMError, LLMProviderError, LLMTimeoutError

_TRANSIENT_STATUS_CODES: frozenset[int] = frozenset({429, 500, 502, 503, 504, 529})
_TRANSIENT_CLASS_FRAGMENTS: tuple[str, ...] = (
    "Timeout",
    "RateLimit",
    "APIConnection",
    "InternalServer",
    "ServiceUnavailable",
    "Overloaded",
)


def extract_status_code(exc: Exception) -> int | None:
    """Extract an HTTP status code from SDK or httpx exceptions when available."""
    direct = getattr(exc, "status_code", None)
    if isinstance(direct, int):
        return direct
    response = getattr(exc, "response", None)
    nested = getattr(response, "status_code", None)
    if isinstance(nested, int):
        return nested
    return None


def is_transient_llm_error(exc: Exception) -> bool:
    """Return True only for transient upstream failures (429, 5xx, timeouts, network resets)."""
    if isinstance(
        exc,
        (
            TimeoutError,
            httpx.TimeoutException,
            httpx.ConnectError,
            httpx.RemoteProtocolError,
        ),
    ):
        return True
    status_code = extract_status_code(exc)
    if status_code is not None:
        return status_code in _TRANSIENT_STATUS_CODES
    class_name = type(exc).__name__
    return any(fragment in class_name for fragment in _TRANSIENT_CLASS_FRAGMENTS)


async def invoke_with_resilience[T](
    operation: Callable[[], Awaitable[T]],
    *,
    provider: str,
    timeout_seconds: float = 30.0,
    max_retries: int = 2,
    backoff_base_seconds: float = 0.25,
    sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> T:
    """Run an async LLM call with timeout and exponential backoff on transient failures."""
    attempts = max(0, max_retries) + 1
    for attempt in range(attempts):
        try:
            async with asyncio.timeout(timeout_seconds):
                return await operation()
        except (TimeoutError, httpx.TimeoutException) as exc:
            if attempt + 1 < attempts:
                await sleep_fn(backoff_base_seconds * (2**attempt))
                continue
            raise LLMTimeoutError(
                f"{provider} request timed out after {timeout_seconds}s ({attempts} attempt(s)).",
                provider=provider,
            ) from exc
        except LLMError:
            raise
        except Exception as exc:
            status_code = extract_status_code(exc)
            transient = is_transient_llm_error(exc)
            if transient and attempt + 1 < attempts:
                await sleep_fn(backoff_base_seconds * (2**attempt))
                continue
            status_hint = f" (HTTP {status_code})" if status_code is not None else ""
            raise LLMProviderError(
                f"{provider} request failed{status_hint}: {exc}",
                provider=provider,
                status_code=status_code,
                retryable=transient,
            ) from exc

    raise LLMProviderError(f"{provider} request exhausted retry attempts.", provider=provider)
