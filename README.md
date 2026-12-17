# Enterprise Research Agent

Agente de investigación empresarial construido con arquitectura limpia en Python 3.12 que combina en paralelo múltiples fuentes de información (**SQL seguro**, **RAG híbrido**, **búsqueda web** y **herramientas MCP v2**), devolviendo informes estructurados con **citas verificables `[E#]`**, **aislamiento multi-tenant**, **borrado RGPD Art. 17 verificable**, **observabilidad JSON auditable** y **controles de seguridad explícitos**.

## Arquitectura

```text
User Query (CLI / FastAPI / Python)
  |
  v
Router (structured output -> multi-tool ResearchPlan)
  |
  +--> SafeSQLTool      (SQLite read-only + SQLGuard AST via sqlglot)
  +--> RAGResearchTool  (Hybrid vector+IDF, tenant isolation, GDPR Art. 17 erasure, pgvector opt.)
  +--> WebSearchTool    (Protocol: Stub / Brave / Tavily -> external_untrusted)
  +--> MCPResearchTool  (Official MCP v2 SDK server + ToolPolicy anti-poisoning)
  |  (LangGraph Send: parallel fan-out / fan-in)
  v
Evidence Fusion & Trust Ordering (verified_internal -> internal_unverified -> external_untrusted)
  |
  v
Report Synthesis (<evidence> tag boundary + EU AI Act Art. 50 disclosure)
  |
  v
Deterministic Citation Validator [E#] + Structured JSON Audit Trail
```

## Controles de seguridad y cumplimiento incorporados

* **Protección de credenciales:** todas las claves y `DATABASE_URL` se encapsulan con `SecretStr` y se redactan automáticamente en diagnósticos (`/health`, `--check-config`) y logs JSON de auditoría.
* **Defensa SQL en profundidad (`SQLGuard`):** validación completa del AST con `sqlglot` (solo `SELECT` o `WITH ... SELECT`, bloqueo de escrituras ocultas en CTEs, comentarios, multi-sentencia, multi-esquema y tablas fuera de lista blanca) más `PRAGMA query_only = ON` a nivel de motor.
* **Gobernanza MCP (`ToolPolicy`):** lista blanca contra *Shadow MCP*, políticas de solo lectura contra *Excessive Agency*, inspección anti-*Tool Poisoning* en `description` e `input_schema` y validación *cross-tenant*.
* **Privacidad en RAG y RGPD:** propagación de `tenant_id` y `data_subject_id` en cada chunk, aislamiento estricto por tenant y borrado físico verificable (`erase_by_data_subject`) con compactación/reindexado HNSW y recibo auditable `ErasureRecord`.
* **Consumo acotado y trazabilidad:** `BudgetGuard` (límites deterministas de pasos y tokens, devolviendo HTTP `429` en la API) y trazas JSON por evento (`AuditEvent`) alineadas con trazabilidad Art. 12 AI Act / AESIA, más aviso de transparencia Art. 50 en cada informe.

## Estado del proyecto (`v0.1.0`)

- [x] **Paso 1:** Estructura `src/`, gestión con `uv`, configuración Pydantic v2 (*lazy* + `SecretStr`), CLI de diagnóstico y CI en GitHub Actions (`ruff`, `mypy`, `pytest`).
- [x] **Paso 2:** Esquemas de dominio (`ResearchPlan`, `Evidence`, `ResearchReport`) y protocolo `LLMClient` (`MockLLM`, `AnthropicLLM`, `OpenAICompatibleLLM` y fábrica).
- [x] **Paso 3:** Orquestación LangGraph con ejecución paralela multi-fuente (`Send`), fusión de evidencias con etiquetas de confianza y validador determinista de citas `[E#]`.
- [x] **Paso 4:** Pipeline RAG híbrido (`data/documents/` con metadatos `tenant_id` / `data_subject_id`, aislamiento multi-tenant, borrado RGPD Art. 17 verificable y adaptador opcional `pgvector`) + herramienta de búsqueda web (`Stub`, `Brave`, `Tavily`).
- [x] **Paso 5:** Políticas de seguridad (`SQLGuard` por AST + `ToolPolicy` contra *Shadow MCP*, *Excessive Agency* y *Tool Poisoning*), herramienta SQL de solo lectura (`SafeSQLTool`) y servidor MCP real con el SDK oficial v2 (`MCPServer` + `ToolAnnotations`).
- [x] **Paso 6:** Observabilidad JSON auditable con redacción de secretos (trazabilidad estilo AESIA), `BudgetGuard` contra consumo ilimitado (pasos/tokens), CLI con `--audit-logs` y API FastAPI (`POST /research`, `GET /health`, `GET /graph`).
- [x] **Paso 7:** Dataset de evaluación (`evaluation/questions.json`) con *regression gate* en CI/CD, `Dockerfile` multi-etapa no-root y `docker-compose.yml` con `pgvector`.

## Instalación y uso local

Requisitos previos: Python 3.12+ y [`uv`](https://docs.astral.sh/uv/).

```bash
# 1. Clonar el repositorio
git clone git@github.com:alvarofdez95/enterprise-research-agent.git
cd enterprise-research-agent

# 2. Instalar entorno y dependencias (modo offline determinista por defecto)
uv sync

# Opcional: instalar SDKs de proveedores externos o PostgreSQL/pgvector
# uv sync --extra anthropic
# uv sync --extra openai
# uv sync --extra pgvector
# uv sync --extra all

# 3. Verificar configuración activa (redacta secretos automáticamente)
uv run enterprise-research-agent --check-config
```

### Ejecutar el agente (CLI)

```bash
# Consulta multi-fuente (SQL + RAG + MCP + Web) aislada por tenant
uv run enterprise-research-agent \
  "Compara nuestras ventas de 2025 por región con tendencias del mercado europeo, documentos internos y cuentas CRM" \
  --tenant-id acme

# Salida en JSON con plan, evidencias, citas validadas, tokens y audit_trail
uv run enterprise-research-agent "Compara ventas con documentos internos" --tenant-id acme --json

# Mostrar trazas JSON de auditoría en tiempo real
uv run enterprise-research-agent "Compara ventas con documentos internos" --tenant-id acme --audit-logs
```

### API HTTP (FastAPI) y Servidor MCP v2

```bash
# Arrancar API HTTP (Swagger en http://127.0.0.1:8000/docs)
uv run enterprise-research-api

# Arrancar servidor MCP v2 por stdio para clientes compatibles
uv run enterprise-mcp-server
```

### Docker Compose (API + PostgreSQL `pgvector`)

```bash
docker compose up --build -d
curl http://127.0.0.1:8000/health
```

## Evaluación automatizada (CI Regression Gate)

El proyecto incluye una batería de 12 casos bilingües en [evaluation/questions.json](evaluation/questions.json) que evalúa *routing* multi-fuente, cobertura de hechos recuperados, validez determinista de citas y pruebas positivas/negativas de aislamiento multi-tenant (`acme` frente a `beta-corp`):

```bash
uv run enterprise-research-eval --fail-under-routing 0.95 --require-strict-security
```

Resultados medidos sobre el pipeline completo en modo determinista offline (`MockLLM` + `SafeSQLTool` + `RAGResearchTool` + `MCPResearchTool` + `StubWebSearchBackend`):

| Métrica | Valor medido |
| :--- | ---: |
| Casos evaluados | 12 |
| Routing Exact Match | 100.0% |
| Mean Routing F1 | 100.0% |
| Citation Validity | 100.0% |
| Tool Success Rate | 100.0% |
| Fact Coverage | 100.0% |
| Multi-Tenant Isolation Pass | 100.0% |
| Latencia media (pipeline offline) | ~8.3 ms |
| Tokens medios estimados / query | 1253.2 |

## Calidad y tests

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy src tests
uv run pytest --cov=enterprise_research_agent --cov-report=term-missing
uv run enterprise-research-eval --fail-under-routing 0.95 --require-strict-security
```

## Licencia

MIT License. Ver [LICENSE](LICENSE) para más detalles.

## Contacto

**Álvaro Fernández Carrasco**

* Email: alvaropenk@gmail.com
* GitHub: [@alvarofdez95](https://github.com/alvarofdez95)
