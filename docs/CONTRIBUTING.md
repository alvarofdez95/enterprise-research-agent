# Guía de contribución

## Configuración de desarrollo

```bash
pip install -e ".[dev]"
```

## Estilo de código

```bash
# Formato
black .

# Linting
ruff check . --fix

# Type checking
mypy . --strict
```

## Tests

```bash
# Ejecutar todos los tests
pytest

# Con cobertura
pytest --cov=. --cov-report=html
```
