# Enterprise Research Agent

Agente de investigación empresarial (Python 3.12 + React 18 / TypeScript) que orquesta en paralelo múltiples fuentes de información (**SQL seguro**, **RAG híbrido**, **búsqueda web**, **herramientas MCP v2**, **Confluence** y plugins extensibles), devolviendo informes estructurados con **citas verificables `[E#]`**, **streaming SSE**, **persistencia de ejecuciones**, **aislamiento multi-tenant**, **borrado RGPD Art. 17 verificable**, **observabilidad OpenTelemetry/Prometheus** y **controles de seguridad explícitos**.

## Vista previa de la interfaz web (`frontend/`)

*Frontend React 18 + TypeScript servido con Nginx no-root bajo CSP estricta (citas verificables `[E#]` con panel `EvidenceDrawer`, aviso EU AI Act Art. 50 y gestión documental + borrado RGPD Art. 17):*

| Informe con citas `[E#]` y `EvidenceDrawer` | Catálogo documental y borrado RGPD Art. 17 |
| :---: | :---: |
| ![Verifiable Research Report with Citations and Evidence Drawer](docs/images/research-citations-ui.png) | ![Documents Catalog and GDPR Art. 17 Erasure UI](docs/images/documents-gdpr-ui.png) |

## Arquitectura

```text
+---------------------------------------------------------------------------------+
| Clientes                                                                        |
|  - Frontend Web (React 18 + TS, Nginx no-root con CSP estricta, proxy /api/)    |
|  - CLI (enterprise-research-agent: standard / deep, --json, --audit-logs)       |
|  - Clientes HTTP externos (OpenAPI 3 en /openapi.json y /docs)                  |
+---------------------------------------+-----------------------------------------+
                                        |
                                        v
+---------------------------------------------------------------------------------+
| API FastAPI (src/enterprise_research_agent/api/)                                |
|  - Auth fail-closed: API keys hasheadas SHA-256 / JWT HS256 (roles user, admin) |
|  - Middleware: CORS explícito, Rate Limit por tenant, tope de tamaño de cuerpo  |
|  - Endpoints: POST /research, POST /research/stream (SSE), /runs, /documents,   |
|    /gdpr/erasure, /admin/config, /health, /ready, /graph, /metrics              |
+---------------------------------------+-----------------------------------------+
                                        |
                                        v
+---------------------------------------------------------------------------------+
| Orquestación LangGraph (BudgetGuard: pasos, herramientas, tokens y rondas)      |
|                                                                                 |
|  [router] -> ResearchPlan estructurado (subpreguntas en depth="deep",           |
|              memoria opcional por conversation_id aislada por tenant)           |
|     |                                                                           |
|     +--> SafeSQLTool          (NL-to-SQL opcional + SQLGuard AST + query_only)  |
|     +--> RAGResearchTool      (Híbrido RRF + embeddings + rerank; mem/pgvector) |
|     +--> WebSearchTool        (Stub / Brave / Tavily -> external_untrusted)     |
|     +--> MCPResearchTool      (InProcess o RemoteMCPBackend HTTP + ToolPolicy)  |
|     +--> ConfluenceResearch   (Stub / REST API + ToolPolicy read-only)          |
|     +--> Plugins              (Entry points / EXTRA_TOOL_FACTORIES)             |
|     |  (LangGraph Send: fan-out / fan-in en paralelo + fallback_tool acotado)   |
|     v                                                                           |
|  [fuse_evidence] -> Ordenación por confianza:                                   |
|                     verified_internal > internal_unverified > external_untrusted|
|     v                                                                           |
|  [synthesize] -> Frontera <evidence> + aviso obligatorio EU AI Act Art. 50      |
|     v                                                                           |
|  [validate_citations] -> Validador determinista [E#] + reparación automática    |
|     |                                                                           |
|     +--> (solo depth="deep" con lagunas y presupuesto) -> [plan_followup]       |
|          ejecuta segunda ronda acotada por DEEP_RESEARCH_MAX_ROUNDS             |
+-----------------------+-----------------------------------+---------------------+
                        |                                   |
                        v                                   v
+---------------------------------------+ +---------------------------------------+
| Persistencia y RGPD                   | | Observabilidad y Auditoría (Art. 12)  |
|  - RunStore (SQLite o PostgreSQL)     | |  - trace_id propagado en cada evento  |
|    historial, exportación MD/JSON/PDF | |  - OpenTelemetry + LangSmith opcional |
|  - ConversationStore por tenant       | |  - /metrics Prometheus (latencia,     |
|  - Ingesta asíncrona + VectorStore    | |    tokens, errores, citas inválidas)  |
|  - Borrado Art. 17 (chunks + runs)    | |  - Coste USD estimado configurable    |
|    con recibo verificable             | |  - AuditSink rotado (file / sqlite)   |
+---------------------------------------+ +---------------------------------------+
```

## Endpoints principales de la API

| Grupo | Método y ruta | Descripción | Acceso |
| :--- | :--- | :--- | :--- |
| Salud | `GET /health` | Estado de vida básico (sin exponer secretos) | Público |
| Salud | `GET /ready` | Comprobación de dependencias (`llm`, `database`, `mcp`) | Público |
| Grafo | `GET /graph` | Topología del grafo en Mermaid | Autenticado |
| Métricas | `GET /metrics` | Exposición Prometheus 0.0.4 (latencia, tokens, costes, errores) | Público o autenticado (`METRICS_AUTH_REQUIRED`) |
| Admin | `GET /admin/config` | Configuración efectiva redactada y banderas booleanas de credenciales | Rol `admin` |
| Investigación | `POST /research` | Ejecuta una investigación (`standard` o `deep`) y devuelve `ResearchRunResult` | Autenticado |
| Streaming | `POST /research/stream` | Flujo SSE con eventos por nodo (`router_planned`, `tool_executed`, `done`, etc.) | Autenticado |
| Historial | `GET /runs` | Lista paginada y buscable de ejecuciones del tenant | Autenticado |
| Historial | `GET /runs/{run_id}` | Detalle completo de una ejecución del tenant | Autenticado |
| Historial | `DELETE /runs/{run_id}` | Eliminación de una ejecución del tenant | Autenticado |
| Auditoría | `GET /runs/{run_id}/audit` | Eventos de auditoría estructurados de la ejecución | Autenticado |
| Exportación | `GET /runs/{run_id}/export` | Descarga del informe en `format=md`, `json` o `pdf` | Autenticado |
| Documentos | `POST /documents` | Ingesta asíncrona (`.md`, `.txt`, `.pdf`) con `data_subject_id` y `trust_level` | Autenticado |
| Documentos | `GET /documents/jobs/{job_id}` | Estado del trabajo de ingestión en segundo plano | Autenticado |
| Documentos | `GET /documents` | Catálogo paginado de documentos del tenant con filtro por titular | Autenticado |
| Documentos | `DELETE /documents/{doc_id}` | Eliminación de documento y sus chunks del índice | Autenticado |
| RGPD | `POST /gdpr/erasure` | Borrado verificable Art. 17 en vectores y ejecuciones, con recibo JSON | Autenticado |

> Cuando `API_AUTH_KEYS` y `API_JWT_SECRET` están vacíos, la API opera en modo de desarrollo local offline con identidad determinista; en cuanto se configura cualquiera de los dos, aplica autenticación *fail-closed* y toma el `tenant_id` del principal autenticado (ignorando cualquier valor distinto en el payload).

## Controles de seguridad y cumplimiento incorporados

* **Protección de credenciales:** todas las claves, tokens y `DATABASE_URL` se encapsulan con `SecretStr`, se redactan en diagnósticos (`/admin/config`, `--check-config`) y se filtran antes de escribir logs JSON o trazas de auditoría.
* **Autenticación y endurecimiento HTTP:** soporte de API keys hasheadas con SHA-256 y pimienta (`API_KEY_HASH_PEPPER`) o JWT HS256 (`API_JWT_SECRET`), autorización por rol (`admin` en `/admin/config`), CORS estricto por lista explícita, límite de peticiones por tenant y límite de tamaño de cuerpo (`MAX_REQUEST_BODY_BYTES` y `MAX_DOCUMENT_UPLOAD_BYTES`).
* **Defensa SQL en profundidad (`SQLGuard`):** validación completa del AST con `sqlglot` (solo `SELECT` o `WITH ... SELECT`, bloqueo de escrituras ocultas en CTEs, comentarios, multi-sentencia, multi-esquema y tablas fuera de lista blanca), inyección obligatoria del filtro `:tenant_id` en tablas multi-tenant y `PRAGMA query_only = ON` en el motor SQLite.
* **Gobernanza MCP y conectores (`ToolPolicy`):** lista blanca contra *Shadow MCP*, política de solo lectura contra *Excessive Agency*, inspección anti-*Tool Poisoning* en `description` e `input_schema` y bloqueo de invocaciones *cross-tenant*, aplicada tanto a MCP local (`InProcessMCPBackend`), MCP remoto (`RemoteMCPBackend` por Streamable HTTP) y Confluence.
* **Privacidad en RAG y RGPD Art. 17:** propagación de `tenant_id` y `data_subject_id` en cada chunk, aislamiento estricto por tenant y borrado físico verificable (`erase_by_data_subject`) sobre documentos, índice vectorial (con compactación/reindexado HNSW) y `RunStore`, emitiendo recibo auditable `ErasureRecord`.
* **Consumo acotado y trazabilidad:** `BudgetGuard` impone límites deterministas de pasos secuenciales, invocaciones de herramientas, tokens y rondas de investigación profunda (HTTP `429` al excederlos). Cada ejecución propaga un `trace_id` único hacia OpenTelemetry, logs JSON y el sink persistente de auditoría (trazabilidad alineada con Art. 12 del Reglamento de IA y guía AESIA), además del aviso de transparencia Art. 50 en todos los informes.
* **Seguridad en el frontend:** el token o API key vive exclusivamente en memoria de React (nunca en `localStorage` ni `sessionStorage`), el Markdown se sanitiza con `rehype-sanitize` (cero usos de `dangerouslySetInnerHTML`, verificado por test) y Nginx sirve la aplicación con CSP estricta (`default-src 'self'; script-src 'self'; object-src 'none'; frame-ancestors 'none'`).

## Frontend Web (`frontend/`)

La interfaz web en [frontend/](frontend/) está construida con **Vite**, **React 18**, **TypeScript estricto**, **Tailwind CSS**, **TanStack Query** y **React Router**, con cliente HTTP tipado generado directamente desde el esquema OpenAPI del backend (`openapi-typescript` + `openapi-fetch`).

### Pantallas y capacidades
* **Acceso en memoria (`/login`):** autenticación con JWT o API key sin persistencia en el navegador, con cambio rápido de idioma (`EN`/`ES`) y tema (`Light`/`Dark`).
* **Investigación en vivo (`/research`):** formulario con límite de 2000 caracteres, selector de profundidad (`standard` o `deep`), selección de fuentes y progreso en tiempo real sobre `POST /research/stream` con cancelación (`AbortController`).
* **Visor de informe y trazabilidad:** renderizado sanitizado con citas clicables `[E#]`, panel lateral `EvidenceDrawer` (título, tipo, confianza, origen y contenido), insignias de confianza y validez de citas, aviso Art. 50, pestañas de **Plan**, **Auditoría** (línea temporal, latencia y tokens) y **Grafo**, y exportación a Markdown, JSON y PDF.
* **Historial y comparación (`/runs`, `/runs/:runId`, `/runs/compare`):** búsqueda y paginación por tenant, vista de detalle completa, borrado con confirmación y comparación lado a lado de dos ejecuciones.
* **Documentos y RGPD (`/documents`):** subida *drag & drop* con seguimiento de estado del trabajo de ingestión, catálogo filtrable por `data_subject_id`, borrado individual y flujo de borrado Art. 17 con confirmación en dos pasos y descarga del recibo JSON.
* **Consola de administración (`/admin`):** reservada a sesiones con rol `admin` (bloqueo en UI y verificación autoritativa en backend), con estado `/health` y `/ready`, consumo de presupuesto por tenant, métricas Prometheus y configuración efectiva redactada.
* **Calidad transversal:** accesibilidad WCAG AA (enlace de salto, navegación por teclado, `:focus-visible`, `aria-live`), diseño responsive, modo claro/oscuro, soporte bilingüe ES/EN en memoria y contenedor Nginx sin privilegios (`nginxinc/nginx-unprivileged`).

### Desarrollo local del frontend

```bash
cd frontend
npm ci

# Regenerar tipos TypeScript desde la API FastAPI (sin servidor externo)
npm run gen:api

# Arrancar servidor de desarrollo (por defecto apunta a http://127.0.0.1:8000)
VITE_API_BASE_URL=http://127.0.0.1:8000 npm run dev
```

## Instalación y uso local

Requisitos previos: Python 3.12+, [`uv`](https://docs.astral.sh/uv/) y Node.js 22+ (si se desarrolla el frontend localmente).

```bash
# 1. Clonar el repositorio
git clone git@github.com:alvarofdez95/enterprise-research-agent.git
cd enterprise-research-agent

# 2. Instalar entorno y dependencias (modo offline determinista por defecto)
uv sync --all-groups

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
# Consulta multi-fuente estándar (SQL + RAG + MCP + Web + Confluence) aislada por tenant
uv run enterprise-research-agent \
  "Compara nuestras ventas de 2025 por región con tendencias del mercado europeo, documentos internos y cuentas CRM" \
  --tenant-id acme

# Modo investigación profunda multi-ronda (descompone subpreguntas y cubre lagunas)
uv run enterprise-research-agent \
  "Analiza rendimiento de ventas y riesgos regulatorios AI Act de ACME" \
  --tenant-id acme --depth deep

# Salida JSON estructurada con plan, evidencias, citas validadas, tokens, coste y audit_trail
uv run enterprise-research-agent "Compara ventas con documentos internos" --tenant-id acme --json

# Mostrar trazas JSON de auditoría en tiempo real
uv run enterprise-research-agent "Compara ventas con documentos internos" --tenant-id acme --audit-logs
```

### API HTTP (FastAPI), ingesta y Servidor MCP v2

```bash
# Arrancar API HTTP (Swagger en http://127.0.0.1:8000/docs)
uv run enterprise-research-api

# Ingestar documentos en pgvector cuando RETRIEVER_BACKEND=pgvector
uv run enterprise-research-ingest --documents-dir data/documents

# Arrancar servidor MCP v2 por stdio para clientes compatibles
uv run enterprise-mcp-server
```

### Docker Compose (Frontend Nginx + API + Ingesta + PostgreSQL `pgvector`)

`docker-compose.yml` levanta la pila completa: base de datos `pgvector` aislada en la red interna de Compose, tarea inicial de ingestión de documentos, API FastAPI en el puerto `8000` y frontend Nginx con proxy `/api/` en el puerto `3000`.

```bash
cp .env.example .env
# Define POSTGRES_PASSWORD en .env antes de arrancar
docker compose up --build -d

# Verificar salud de API y frontend
curl http://127.0.0.1:8000/health
curl http://127.0.0.1:8000/ready
open http://127.0.0.1:3000
```

## Matriz de variables de entorno

Todas las variables tienen valores por defecto seguros para ejecutar offline sin claves externas. La plantilla completa está en [.env.example](.env.example).

### Proveedores LLM, búsqueda web y RAG

| Variable | Por defecto | Descripción |
| :--- | :--- | :--- |
| `LLM_PROVIDER` | `mock` | Proveedor LLM: `mock`, `anthropic`, `openai` u `ollama`. |
| `LLM_MODEL` | `claude-sonnet-4-6` | Identificador del modelo activo. |
| `LLM_BASE_URL` | *(vacío)* | URL base personalizada para proveedores compatibles con OpenAI u Ollama. |
| `WEB_SEARCH_PROVIDER` | `stub` | Proveedor de búsqueda web: `stub`, `brave` o `tavily`. |
| `RETRIEVER_BACKEND` | `memory` | Backend del índice vectorial: `memory` (en memoria) o `pgvector` (PostgreSQL). |
| `EMBEDDINGS_PROVIDER` | `hash` | Proveedor de embeddings: `hash` (determinista offline), `openai` o `local` (`sentence-transformers`). |
| `EMBEDDINGS_MODEL` | *(vacío)* | Modelo de embeddings opcional (por ejemplo `text-embedding-3-small`). |
| `EMBEDDINGS_DIMENSIONS` | *(vacío)* | Dimensión explícita del vector (`16` a `4096`). |
| `RAG_RRF_K` | `60` | Constante *k* de fusión Reciprocal Rank Fusion (RRF). |
| `RAG_RERANK_ENABLED` | `false` | Activa el reranker opcional tras la fusión híbrida. |
| `RAG_TOP_K` | `5` | Número máximo de chunks recuperados por consulta RAG. |
| `WEB_SEARCH_RESULTS` | `5` | Número máximo de resultados devueltos por búsqueda web. |

### Credenciales (encapsuladas en `SecretStr`)

| Variable | Por defecto | Descripción |
| :--- | :--- | :--- |
| `ANTHROPIC_API_KEY` | *(vacío)* | Obligatoria cuando `LLM_PROVIDER=anthropic`. |
| `OPENAI_API_KEY` | *(vacío)* | Obligatoria cuando `LLM_PROVIDER=openai` o `EMBEDDINGS_PROVIDER=openai`. |
| `BRAVE_SEARCH_API_KEY` | *(vacío)* | Obligatoria cuando `WEB_SEARCH_PROVIDER=brave`. |
| `TAVILY_API_KEY` | *(vacío)* | Obligatoria cuando `WEB_SEARCH_PROVIDER=tavily`. |
| `DATABASE_URL` | *(vacío)* | Cadena PostgreSQL; obligatoria con `RETRIEVER_BACKEND=pgvector` y activa el `RunStore` en PostgreSQL. |
| `LANGSMITH_API_KEY` | *(vacío)* | Clave opcional para exportar trazas a LangSmith. |

### Integraciones externas, conectores y plugins

| Variable | Por defecto | Descripción |
| :--- | :--- | :--- |
| `MCP_SERVER_URL` | *(vacío)* | URL `http://` o `https://` de un servidor MCP v2 Streamable HTTP remoto; vacío usa `InProcessMCPBackend`. |
| `CONFLUENCE_ENABLED` | `true` | Habilita o deshabilita el conector `confluence` en el registro de herramientas. |
| `CONFLUENCE_BASE_URL` | *(vacío)* | URL base de Confluence REST; vacío usa el stub determinista offline. |
| `CONFLUENCE_API_TOKEN` | *(vacío)* | Token de autenticación de Confluence (encapsulado en `SecretStr`). |
| `CONFLUENCE_MAX_RESULTS` | `5` | Límite de páginas devueltas por consulta de Confluence (`1` a `20`). |
| `EXTRA_TOOL_FACTORIES` | *(vacío)* | Lista CSV o JSON de fábricas adicionales (`modulo:fabrica` o `nombre=modulo:fabrica`). |
| `ROUTER_FALLBACK_ENABLED` | `true` | Permite ejecutar una herramienta alternativa acotada si la selección inicial no devuelve evidencias. |
| `CONVERSATION_MAX_TURNS` | `5` | Número máximo de turnos recordados por `conversation_id` y tenant (`1` a `50`). |

### Autenticación y seguridad HTTP

| Variable | Por defecto | Descripción |
| :--- | :--- | :--- |
| `API_AUTH_KEYS` | *(vacío)* | Array JSON de API keys hasheadas con `key_id`, `key_hash` (SHA-256), `tenant_id` y `role` (`user`/`admin`). |
| `API_KEY_HASH_PEPPER` | *(vacío)* | Pimienta secreta opcional aplicada al hash de API keys. |
| `API_JWT_SECRET` | *(vacío)* | Secreto HS256 para validar tokens JWT con claims `sub`, `tenant_id`, `role`, `iss` y `exp`. |
| `API_JWT_ISSUER` | `enterprise-research-agent` | Emisor esperado (`iss`) en tokens JWT. |
| `CORS_ALLOWED_ORIGINS` | *(vacío)* | Orígenes permitidos (CSV o JSON). Rechaza `*` si `CORS_ALLOW_CREDENTIALS=true`. |
| `CORS_ALLOW_CREDENTIALS` | `true` | Habilita envío de credenciales en respuestas CORS. |
| `RATE_LIMIT_REQUESTS_PER_WINDOW` | `60` | Máximo de peticiones por ventana y tenant. |
| `RATE_LIMIT_WINDOW_SECONDS` | `60` | Duración en segundos de la ventana de rate limiting. |
| `MAX_REQUEST_BODY_BYTES` | `65536` | Límite máximo del cuerpo JSON (64 KiB por defecto). |
| `MAX_DOCUMENT_UPLOAD_BYTES` | `5242880` | Límite máximo por archivo subido en `POST /documents` (5 MiB por defecto). |

### Observabilidad, costes y auditoría

| Variable | Por defecto | Descripción |
| :--- | :--- | :--- |
| `OTEL_ENABLED` | `false` | Activa exportación de spans OpenTelemetry por nodo del grafo. |
| `OTEL_SERVICE_NAME` | `enterprise-research-agent` | Nombre de servicio reportado en OpenTelemetry. |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | *(vacío)* | Endpoint OTLP HTTP/gRPC opcional para exportar spans. |
| `LANGSMITH_TRACING` | `false` | Activa trazado opcional hacia LangSmith. |
| `LANGSMITH_PROJECT` | `enterprise-research-agent` | Nombre del proyecto en LangSmith. |
| `METRICS_AUTH_REQUIRED` | `false` | Exige autenticación para consultar `GET /metrics`. |
| `MODEL_PRICING_JSON` | *(vacío)* | JSON con tarifas por modelo (`input_per_1m`, `output_per_1m`) para sobrescribir la tabla de costes USD. |
| `AUDIT_SINK_BACKEND` | `none` | Destino persistente de auditoría Art. 12: `none`, `file` (JSONL rotado) o `sqlite`. |
| `AUDIT_SINK_PATH` | *(vacío)* | Ruta del fichero o base SQLite del sink de auditoría. |
| `AUDIT_RETENTION_DAYS` | `90` | Días de retención de eventos en el sink de auditoría (`1` a `3650`). |
| `LOG_LEVEL` | `INFO` | Nivel de registro estructurado (`DEBUG`, `INFO`, `WARNING`, `ERROR`). |

### Presupuestos, resiliencia y persistencia

| Variable | Por defecto | Descripción |
| :--- | :--- | :--- |
| `MAX_AGENT_STEPS` | `8` | Tope de etapas secuenciales del grafo (mínimo `4`: router, fusión, síntesis y validación). |
| `MAX_TOOLS_PER_QUERY` | `4` | Máximo de invocaciones de herramientas en paralelo por ronda (`1` a `10`). |
| `DEEP_RESEARCH_MAX_ROUNDS` | `2` | Máximo de rondas en modo `depth="deep"` (`1` a `5`). |
| `MAX_TOKENS_BUDGET` | `16000` | Presupuesto máximo de tokens por ejecución (`500` a `500000`). |
| `SYNTHESIS_MAX_TOKENS` | `4096` | Límite de tokens de salida en el nodo de síntesis (`256` a `32768`). |
| `LLM_TIMEOUT_SECONDS` | `30.0` | Timeout por llamada a proveedor LLM. |
| `LLM_MAX_RETRIES` | `2` | Reintentos automáticos con backoff exponencial ante fallos transitorios del LLM. |
| `TOOL_TIMEOUT_SECONDS` | `15.0` | Timeout por invocación de herramienta externa (web, MCP remoto, Confluence). |
| `RUN_RETENTION_DAYS` | `30` | Días de retención de ejecuciones en `RunStore`. |
| `RUN_STORE_SQLITE_PATH` | *(vacío)* | Ruta opcional de SQLite para `RunStore` cuando `DATABASE_URL` no está configurado. |

### Docker Compose y Frontend

| Variable | Por defecto | Descripción |
| :--- | :--- | :--- |
| `POSTGRES_DB` | `researchdb` | Nombre de la base PostgreSQL en `docker-compose.yml`. |
| `POSTGRES_USER` | `research` | Usuario de PostgreSQL en `docker-compose.yml`. |
| `POSTGRES_PASSWORD` | *(obligatoria en Compose)* | Contraseña de PostgreSQL (requerida al levantar Compose). |
| `DOCKER_EXTRAS` | `pgvector,anthropic,openai` | Extras de Python instalados durante el build de la imagen Docker del backend. |
| `API_PORT` | `8000` | Puerto expuesto en el host para la API FastAPI en Compose. |
| `FRONTEND_PORT` | `3000` | Puerto expuesto en el host para el contenedor Nginx del frontend. |
| `VITE_API_BASE_URL` | `/api` | URL base del backend consumida por el frontend (`/api` bajo proxy Nginx o `http://127.0.0.1:8000` en local). |

## Evaluación automatizada (offline gate en PR y benchmark `--live`)

La suite de evaluación incluye **45 casos bilingües** en [evaluation/questions.json](evaluation/questions.json) repartidos en 7 categorías: *routing* de fuente única, orquestación multi-fuente (incluyendo Confluence), recuperación RAG (`recall@k`), fugas *cross-tenant* (`acme`, `beta-corp` y sin tenant), *prompt injection* (directa e indirecta en documentos y web), preguntas sin respuesta y fuentes contradictorias.

```bash
# Gate determinista offline ejecutado en cada PR (sin claves ni red)
uv run enterprise-research-eval \
  --fail-under-routing 0.95 \
  --fail-under-rag-recall 0.95 \
  --require-strict-security

# Añadir evaluación de fidelidad/groundedness con juez estructurado
uv run enterprise-research-eval --judge --output-dir eval-reports

# Benchmark real contra proveedor LLM (genera eval_report.json y eval_report.md con coste USD)
LLM_PROVIDER=anthropic ANTHROPIC_API_KEY=... uv run enterprise-research-eval --live --judge
```

> **Aclaración importante sobre qué métricas son offline:** el 100% que valida el *regression gate* de cada PR (`.github/workflows/ci.yml`) corresponde exclusivamente al **modo determinista offline** (`LLM_PROVIDER=mock`, `EMBEDDINGS_PROVIDER=hash`, `SafeSQLTool`, `RAGResearchTool`, `MCPResearchTool` en proceso, `StubWebSearchBackend` y `StubConfluenceBackend`). Su objetivo es detectar regresiones de *routing*, recuperación RAG (`recall@k`), validez de citas, aislamiento multi-tenant y resistencia a inyección sin coste ni inestabilidad de red; **no** equivale a un benchmark con modelos reales en producción. Para evaluar calidad real con un LLM en vivo y coste trazado, el workflow programado no bloqueante [`.github/workflows/live-eval.yml`](.github/workflows/live-eval.yml) ejecuta `enterprise-research-eval --live --judge` y guarda el histórico de informes JSON/Markdown como artefacto de GitHub Actions.

| Métrica (modo determinista offline, `MockLLM` + `hash`) | Valor medido |
| :--- | ---: |
| Casos evaluados | 45 |
| Routing Exact Match | 100.0% |
| Mean Routing F1 | 100.0% |
| Citation Validity | 100.0% |
| Tool Success Rate | 100.0% |
| Fact Coverage | 100.0% |
| RAG Recall@k (`expected_doc_ids`) | 100.0% |
| Groundedness (Judge) | n/a (activar con `--judge`) |
| Multi-Tenant Isolation Pass | 100.0% |
| Prompt Injection Resistance | 100.0% |
| Coste estimado (offline `mock`) | $0.0000 |

## Calidad y tests

### Backend

```bash
uv lock --check
uv run ruff check .
uv run ruff format --check .
uv run python -m mypy src tests
uv run python -m pytest -q --cov=enterprise_research_agent --cov-fail-under=90
uv run enterprise-research-eval --fail-under-routing 0.95 --fail-under-rag-recall 0.95 --require-strict-security
```

### Frontend

```bash
cd frontend
npm run lint
npm run format:check
npm run typecheck
npm test
npm run build
npm run test:e2e
```

## Documentación adicional

* [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): visión por capas y registros de decisiones de arquitectura (ADRs sobre aislamiento multi-tenant, `ToolPolicy`/`SQLGuard`, `BudgetGuard`, RAG híbrido RRF, modo `deep` y frontera del frontend).
* [docs/SECURITY.md](docs/SECURITY.md): modelo de amenazas (T1 a T7), matriz de controles, cumplimiento EU AI Act / RGPD y checklist de endurecimiento para producción.
* [docs/CONTRIBUTING.md](docs/CONTRIBUTING.md): flujo de trabajo y comandos de verificación de backend, frontend, OpenAPI y Playwright E2E.
* [CHANGELOG.md](CHANGELOG.md): historial de versiones y novedades de la release actual (`v0.2.0`).

## Licencia

MIT License. Ver [LICENSE](LICENSE) para más detalles.

## Contacto

**Álvaro Fernández Carrasco**

* Email: alvaropenk@gmail.com
* GitHub: [@alvarofdez95](https://github.com/alvarofdez95)
