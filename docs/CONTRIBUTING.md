# Guía de contribución

## Configuración de desarrollo

Este proyecto utiliza `uv` y `pyproject.toml` como única fuente de dependencias (Python 3.12).

```bash
uv sync
```

## Calidad de código

```bash
# Linting
uv run ruff check .

# Formato
uv run ruff format --check .

# Tipado estático
uv run mypy src tests
```

## Tests

```bash
# Ejecutar tests con cobertura
uv run pytest --cov=enterprise_research_agent --cov-report=term-missing
```
