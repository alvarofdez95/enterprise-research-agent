# Guía de contribución

## Requisitos previos

* **Backend:** Python 3.12+ y [`uv`](https://docs.astral.sh/uv/) (`pyproject.toml` y `uv.lock` son la única fuente de dependencias).
* **Frontend:** Node.js 22+ y `npm` (`frontend/package.json` y `frontend/package-lock.json`).

## Configuración de desarrollo

### Backend

```bash
# Instalar dependencias de runtime y desarrollo
uv sync --all-groups

# Opcional: instalar extras de proveedores LLM o PostgreSQL/pgvector
# uv sync --all-groups --extra all
```

### Frontend

```bash
cd frontend
npm ci
```

## Flujo de trabajo con Git

1. Crea una rama desde `main` con un prefijo claro (`feat/`, `fix/`, `refactor/`, `docs/`).
2. Mantén cada Pull Request acotado a un objetivo concreto y acompañado de tests nuevos.
3. No introduzcas llamadas de red reales en tests ni en la configuración por defecto (`LLM_PROVIDER=mock` debe funcionar siempre 100% offline).
4. Nunca debilites los controles de seguridad existentes (`SQLGuard`, `ToolPolicy`, aislamiento multi-tenant, redacción de secretos, token en memoria o CSP).
5. Si modificas endpoints o esquemas de FastAPI, regenera el contrato OpenAPI del frontend (`cd frontend && npm run gen:api`) e incluye `frontend/openapi.json` y `frontend/src/api/schema.d.ts` en el mismo PR.
6. Si añades o eliminas variables en `Settings` (`src/enterprise_research_agent/config.py`), actualiza también `.env.example` y la matriz de `README.md` (los tests de configuración verifican su paridad).

## Calidad y verificación antes de abrir PR

### Backend

> En algunos entornos macOS donde `uv run pytest` o `uv run mypy` fallen al lanzar el ejecutable, utiliza `uv run python -m pytest` y `uv run python -m mypy`.

```bash
# Comprobar lockfile
uv lock --check

# Linting y formato
uv run ruff check .
uv run ruff format --check .

# Tipado estático estricto
uv run python -m mypy src tests

# Tests unitarios y de integración con cobertura mínima del 90%
uv run python -m pytest -q -W default --cov=enterprise_research_agent --cov-fail-under=90

# Gate de evaluación determinista offline
uv run enterprise-research-eval \
  --fail-under-routing 0.95 \
  --fail-under-rag-recall 0.95 \
  --require-strict-security
```

### Frontend

```bash
cd frontend

# Regenerar tipos desde FastAPI OpenAPI (si cambió la API)
npm run gen:api

# Linting, formato y comprobación de tipos TypeScript
npm run lint
npm run format:check
npm run typecheck

# Tests unitarios y de componentes (Vitest + Testing Library)
npm test

# Build de producción (Vite)
npm run build

# Pruebas E2E con Playwright contra FastAPI real en modo mock
# (Instalar Chromium una sola vez con: npx playwright install chromium)
npm run test:e2e
```

### Validación de Docker Compose

```bash
POSTGRES_PASSWORD=ci_smoke_pass docker compose config -q
```

## Convenciones de documentación y seguridad

* Usa `SecretStr` para cualquier nueva credencial en `Settings` y evita incluir prefijos reales de claves en tests o ejemplos.
* En el frontend, nunca guardes tokens en `localStorage` ni `sessionStorage` y nunca utilices `dangerouslySetInnerHTML`.
* Consulta [ARCHITECTURE.md](ARCHITECTURE.md) y [SECURITY.md](SECURITY.md) antes de modificar el grafo de orquestación, el registro de herramientas o las políticas de aislamiento.
