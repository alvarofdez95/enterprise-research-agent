# syntax=docker/dockerfile:1

ARG UV_VERSION=0.12.15
FROM ghcr.io/astral-sh/uv:${UV_VERSION} AS uv-bin

FROM python:3.12-slim AS builder

ARG EXTRAS=pgvector,anthropic,openai

COPY --from=uv-bin /uv /uvx /bin/

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

COPY pyproject.toml uv.lock README.md ./
RUN set -eu; \
    extra_args=""; \
    old_ifs="$IFS"; IFS=","; \
    for extra in $EXTRAS; do \
        extra="$(printf '%s' "$extra" | tr -d '[:space:]')"; \
        if [ -n "$extra" ]; then \
            extra_args="$extra_args --extra $extra"; \
        fi; \
    done; \
    IFS="$old_ifs"; \
    uv sync --locked --no-dev --no-install-project $extra_args

COPY src ./src
COPY data ./data
COPY evaluation ./evaluation
RUN set -eu; \
    extra_args=""; \
    old_ifs="$IFS"; IFS=","; \
    for extra in $EXTRAS; do \
        extra="$(printf '%s' "$extra" | tr -d '[:space:]')"; \
        if [ -n "$extra" ]; then \
            extra_args="$extra_args --extra $extra"; \
        fi; \
    done; \
    IFS="$old_ifs"; \
    uv sync --locked --no-dev $extra_args


FROM python:3.12-slim AS runtime

RUN groupadd --system appgroup && useradd --system --gid appgroup --create-home appuser

WORKDIR /app
COPY --from=builder --chown=appuser:appgroup /app /app

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    API_HOST="0.0.0.0" \
    API_PORT="8000"

USER appuser
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import os, urllib.request; port = os.environ.get('API_PORT', '8000'); urllib.request.urlopen(f'http://127.0.0.1:{port}/health', timeout=3)"

CMD ["enterprise-research-api"]
