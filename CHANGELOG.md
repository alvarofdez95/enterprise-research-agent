# Changelog

Todos los cambios relevantes de **Enterprise Research Agent** se documentan en este archivo siguiendo el formato [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/) y [Versionado Semántico](https://semver.org/lang/es/).

## [0.2.0] - 2026-12-29

### Añadido

* **Autenticación y endurecimiento de la API HTTP:** soporte *fail-closed* de API keys hasheadas (SHA-256 / HMAC-SHA256 con `API_KEY_HASH_PEPPER`) y tokens JWT HS256 (`API_JWT_SECRET`), roles `user`/`admin`, CORS explícito, rate limiting por tenant, tope de tamaño de cuerpo (`MAX_REQUEST_BODY_BYTES` y `MAX_DOCUMENT_UPLOAD_BYTES`) y comprobaciones `/ready` y `/admin/config`.
* **Streaming SSE en vivo (`POST /research/stream`):** emisión de eventos en tiempo real por nodo del grafo con soporte de cancelación de cliente.
* **Persistencia de ejecuciones e historial (`RunStore`):** almacenamiento en SQLite o PostgreSQL (`DATABASE_URL`) aislado por tenant con retención configurable (`RUN_RETENTION_DAYS`), endpoints `GET /runs`, `GET /runs/{run_id}`, `DELETE /runs/{run_id}`, `GET /runs/{run_id}/audit` y exportación `GET /runs/{run_id}/export` en Markdown, JSON y PDF.
* **Gestión de documentos y RGPD Art. 17 vía API:** subida asíncrona multipart (`POST /documents`, `GET /documents/jobs/{job_id}`), catálogo filtrable por `data_subject_id` (`GET /documents`, `DELETE /documents/{doc_id}`) y borrado físico verificable (`POST /gdpr/erasure`) coordinado entre índice vectorial y `RunStore` con recibo `ErasureRecord`.
* **RAG híbrido avanzado:** fusión Reciprocal Rank Fusion (`RAG_RRF_K`) en memoria y `pgvector`, proveedores de embeddings intercambiables (`hash`, `openai`, `local`) y reranker opcional (`RAG_RERANK_ENABLED`).
* **NL-to-SQL controlado y resiliencia LLM:** generación SQL estructurada opcional en `SafeSQLTool` protegida por `SQLGuard` AST, reintentos con backoff exponencial y timeouts en proveedores LLM (`LLM_TIMEOUT_SECONDS`, `LLM_MAX_RETRIES`, `TOOL_TIMEOUT_SECONDS`) y soporte para `ollama`.
* **Observabilidad y costes:** propagación de `trace_id`, spans OpenTelemetry (`OTEL_*`), trazado opcional LangSmith, endpoint Prometheus `GET /metrics` (`METRICS_AUTH_REQUIRED`), cálculo de coste estimado por modelo (`MODEL_PRICING_JSON`) y `AuditSink` persistente rotado (`file` o `sqlite`) alineado con Art. 12 del Reglamento de IA.
* **Extensibilidad de fuentes y conversación:** `ToolName` extensible con registro vía *entry points*, `EXTRA_TOOL_FACTORIES` o registro programático, conector `ConfluenceResearchTool` gobernado por `ToolPolicy`, cliente MCP remoto Streamable HTTP (`RemoteMCPBackend` vía `MCP_SERVER_URL`), `fallback_tool` acotado y memoria de conversación por tenant (`conversation_id`, `CONVERSATION_MAX_TURNS`).
* **Modo de investigación profunda (`depth="deep"`):** descomposición en subpreguntas y segunda ronda dirigida por `limitations` gobernada por `BudgetGuard` (`DEEP_RESEARCH_MAX_ROUNDS`), disponible en API, SSE, CLI (`--depth deep`) y frontend.
* **Evaluación ampliada:** batería de 45 casos bilingües (incluyendo *prompt injection* en documentos/web, fugas *cross-tenant*, preguntas sin respuesta, conflictos entre fuentes y Confluence), métricas de `RAG Recall@k`, juez opcional de *groundedness* (`--judge`) y workflow programado `--live` en `.github/workflows/live-eval.yml`.
* **Frontend web completo (`frontend/`):** aplicación Vite + React 18 + TypeScript estricto + Tailwind + TanStack Query + cliente tipado generado desde OpenAPI (`/login`, `/research` en vivo por SSE, visor de informe con citas `[E#]` y `EvidenceDrawer`, pestañas de Plan/Auditoría/Grafo, `/runs` con detalle y comparación `/runs/compare`, `/documents` con subida *drag & drop* y borrado RGPD Art. 17, `/admin` protegido por rol).
* **Calidad transversal del frontend:** accesibilidad WCAG AA, modo claro/oscuro, i18n ES/EN en memoria, sanitización `rehype-sanitize` con cero `dangerouslySetInnerHTML`, contenedor Nginx sin privilegios con CSP estricta en `docker-compose.yml` y pruebas E2E con Playwright en CI.
* **Documentación técnica:** `README.md` actualizado con frontend y matriz completa de variables de entorno, [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) (ADRs), [docs/SECURITY.md](docs/SECURITY.md) (modelo de amenazas) y [docs/CONTRIBUTING.md](docs/CONTRIBUTING.md) ampliado.

### Cambiado

* `SQLGuard` aplica inyección y validación parametrizada de `:tenant_id` a nivel de AST en tablas multi-tenant (`sales`, `customers`), impidiendo evasiones por `OR 1=1`, sombreado en CTEs y parámetros posicionales.
* `BudgetGuard` desacopla etapas secuenciales (`MAX_AGENT_STEPS`) de invocaciones paralelas de herramientas (`MAX_TOOLS_PER_QUERY`) e incorpora control de rondas (`DEEP_RESEARCH_MAX_ROUNDS`).
* `MCPResearchTool` deduplica autorización y ejecución en `_execute_authorized_call()`, y los datos de ejemplo del servidor MCP se extraen a `mcp_server/fixtures.py` con filtrado *fail-closed*.
* Bucle automático de reparación de citas (`repair_report`) cuando `validate_citations` detecta referencias inválidas o inconsistentes.
* `docker-compose.yml` mantiene PostgreSQL en red interna sin publicar puerto en el host y añade los servicios `ingest` y `frontend`.

### Corregido

* Eliminada la exposición accidental de datos entre tenants en consultas SQL agregadas o sin cláusula `WHERE`.
* Corregida la selección dinámica del último ejercicio fiscal en `SafeSQLTool` y los falsos bloqueos de presupuesto al seleccionar múltiples herramientas en paralelo.
* Eliminados campos huérfanos en `Settings` y garantizada la paridad entre `config.py`, `.env.example` y `README.md` mediante pruebas automáticas.

## [0.1.0] - 2026-12-17

### Añadido

* Primera versión funcional de **Enterprise Research Agent** con estructura `src/` gestionada por `uv` y Python 3.12.
* Orquestador LangGraph con ejecución paralela multi-fuente (`SafeSQLTool`, `RAGResearchTool`, `WebSearchTool` y `MCPResearchTool` con servidor MCP v2 en proceso).
* Controles iniciales de seguridad (`SQLGuard`, `ToolPolicy`, `BudgetGuard`, redacción de secretos con `SecretStr` y aviso EU AI Act Art. 50).
* Pipeline RAG híbrido en memoria y adaptador inicial `pgvector` con borrado RGPD Art. 17.
* CLI (`enterprise-research-agent`), API FastAPI inicial (`POST /research`, `GET /health`, `GET /graph`), servidor MCP v2 por stdio, suite de evaluación inicial y Docker multi-etapa.
