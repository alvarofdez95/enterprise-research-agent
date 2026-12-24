"""API security middleware: per-tenant rate limiting, CORS, body caps, and security headers."""

import math
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from enterprise_research_agent.config import Settings

_DOCS_PATHS: frozenset[str] = frozenset({"/docs", "/docs/oauth2-redirect", "/redoc"})

_COMMON_SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"permissions-policy", b"geolocation=(), microphone=(), camera=()"),
    (b"cache-control", b"no-store"),
)
_STRICT_API_CSP: tuple[bytes, bytes] = (
    b"content-security-policy",
    b"default-src 'none'; frame-ancestors 'none'",
)


@dataclass(frozen=True, slots=True)
class RateLimitDecision:
    """Outcome of evaluating a sliding-window rate-limit bucket."""

    allowed: bool
    limit: int
    remaining: int
    reset_after_seconds: int

    def response_headers(self) -> dict[str, str]:
        """Return standard rate-limit headers for HTTP responses."""
        headers = {
            "X-RateLimit-Limit": str(self.limit),
            "X-RateLimit-Remaining": str(self.remaining),
            "X-RateLimit-Reset": str(self.reset_after_seconds),
        }
        if not self.allowed:
            headers["Retry-After"] = str(self.reset_after_seconds)
        return headers


class TenantRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter partitioned by tenant key."""

    def __init__(
        self,
        *,
        max_requests: int = 60,
        window_seconds: int = 60,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if max_requests <= 0:
            raise ValueError("max_requests must be positive.")
        if window_seconds <= 0:
            raise ValueError("window_seconds must be positive.")
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._clock = clock or time.monotonic
        self._buckets: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def check_and_record(self, tenant_key: str) -> RateLimitDecision:
        """Record a request if within quota, or deny with retry-after metadata."""
        now = self._clock()
        cutoff = now - self.window_seconds
        with self._lock:
            bucket = self._buckets.get(tenant_key)
            if bucket is None:
                bucket = deque()
                self._buckets[tenant_key] = bucket

            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= self.max_requests:
                reset_after = max(1, math.ceil(bucket[0] + self.window_seconds - now))
                return RateLimitDecision(
                    allowed=False,
                    limit=self.max_requests,
                    remaining=0,
                    reset_after_seconds=reset_after,
                )

            bucket.append(now)
            remaining = self.max_requests - len(bucket)
            reset_after = max(1, math.ceil(bucket[0] + self.window_seconds - now))
            return RateLimitDecision(
                allowed=True,
                limit=self.max_requests,
                remaining=remaining,
                reset_after_seconds=reset_after,
            )


class BodySizeLimitMiddleware:
    """Pure ASGI middleware enforcing a maximum HTTP request body size (HTTP 413)."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        settings_provider: Callable[[], Settings],
    ) -> None:
        self.app = app
        self._settings_provider = settings_provider

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        max_bytes = self._settings_provider().max_request_body_bytes
        method = str(scope.get("method", "GET")).upper()
        has_body_header = False
        for name, value in scope.get("headers", ()):
            lower_name = name.lower()
            if lower_name == b"content-length":
                has_body_header = True
                try:
                    declared = int(value.decode("ascii").strip())
                except ValueError:
                    continue
                if declared > max_bytes:
                    await self._send_too_large(scope, receive, send, max_bytes)
                    return
            elif lower_name == b"transfer-encoding":
                has_body_header = True

        if method in {"GET", "HEAD", "OPTIONS"} and not has_body_header:
            await self.app(scope, receive, send)
            return

        chunks: list[bytes] = []
        received_bytes = 0
        more_body = True
        while more_body:
            message = await receive()
            msg_type = message["type"]
            if msg_type == "http.disconnect":
                return
            if msg_type != "http.request":
                continue
            body_chunk = message.get("body", b"")
            received_bytes += len(body_chunk)
            if received_bytes > max_bytes:
                await self._send_too_large(scope, receive, send, max_bytes)
                return
            chunks.append(body_chunk)
            more_body = bool(message.get("more_body", False))

        buffered = b"".join(chunks)
        body_sent = False

        async def _replay_receive() -> Message:
            nonlocal body_sent
            if not body_sent:
                body_sent = True
                return {"type": "http.request", "body": buffered, "more_body": False}
            return await receive()

        await self.app(scope, _replay_receive, send)

    @staticmethod
    async def _send_too_large(
        scope: Scope,
        receive: Receive,
        send: Send,
        max_bytes: int,
    ) -> None:
        response = JSONResponse(
            status_code=413,
            content={"detail": f"Request body exceeds maximum allowed size of {max_bytes} bytes."},
        )
        await response(scope, receive, send)


class LazyCORSMiddleware:
    """ASGI wrapper delegating to Starlette CORSMiddleware resolved lazily from Settings."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        settings_provider: Callable[[], Settings],
    ) -> None:
        self.app = app
        self._settings_provider = settings_provider
        self._cached_key: tuple[tuple[str, ...], bool] | None = None
        self._cors_app: ASGIApp | None = None

    def _get_cors_app(self) -> ASGIApp:
        active = self._settings_provider()
        key = (tuple(active.cors_allowed_origins), active.cors_allow_credentials)
        if self._cors_app is None or self._cached_key != key:
            self._cached_key = key
            self._cors_app = CORSMiddleware(
                self.app,
                allow_origins=list(active.cors_allowed_origins),
                allow_credentials=active.cors_allow_credentials,
                allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
                allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
                expose_headers=[
                    "X-RateLimit-Limit",
                    "X-RateLimit-Remaining",
                    "X-RateLimit-Reset",
                    "Retry-After",
                ],
            )
        return self._cors_app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        cors_app = self._get_cors_app()
        await cors_app(scope, receive, send)


class SecurityHeadersMiddleware:
    """Pure ASGI middleware attaching hardening security headers to every HTTP response."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = str(scope.get("path", ""))

        async def _send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", ()))
                existing = {name.lower() for name, _ in headers}
                for header_name, header_val in _COMMON_SECURITY_HEADERS:
                    if header_name not in existing:
                        headers.append((header_name, header_val))
                if path not in _DOCS_PATHS and _STRICT_API_CSP[0] not in existing:
                    headers.append(_STRICT_API_CSP)
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, _send_with_headers)
