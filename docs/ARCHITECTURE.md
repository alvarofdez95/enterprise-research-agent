# Arquitectura y Decisiones de Diseño (ADRs)

Este documento describe la arquitectura técnica de **Enterprise Research Agent** y recoge los registros de decisiones de arquitectura (ADR) que justifican los límites de aislamiento multi-tenant, la gobernanza de herramientas, los presupuestos de ejecución, la recuperación híbrida con borrado RGPD, el modo de investigación profunda y la frontera de seguridad del frontend.

## 1. Visión general por capas

El sistema se organiza en seis capas con responsabilidades aisladas y contratos tipados mediante Pydantic v2 en Python y OpenAPI 3 + TypeScript estricto en el frontend:

1. **Capa de clientes (`frontend/`, `cli.py`):**
   - Consola SPA en React 18 + TypeScript servida desde Nginx sin privilegios (`frontend/nginx.conf`), comunicada con la API a través de `/api/` mediante un cliente generado desde `/openapi.json`.
   - CLI (`enterprise-research-agent`) para ejecución local estándar o profunda (`--depth deep`), inspección de configuración redactada (`--check-config`) y salida JSON/auditoría.
2. **Capa HTTP y seguridad de perímetro (`src/enterprise_research_agent/api/`):**
   - `auth.py`: autenticación *fail-closed* con API keys hasheadas (SHA-256 / HMAC-SHA256) y tokens JWT HS256, resolviendo un `AuthPrincipal` inmutable (`subject`, `tenant_id`, `role`).
   - `middleware.py`: CORS estricto, limitación de peticiones por tenant y ventana deslizante, y control de tamaño máximo de petición (`MAX_REQUEST_BODY_BYTES` y `MAX_DOCUMENT_UPLOAD_BYTES`).
   - `app.py`: exposición síncrona (`POST /research`), streaming SSE en tiempo real (`POST /research/stream`), gestión de historial y exportaciones (`/runs`), ingesta asíncrona de documentos (`/documents`), borrado RGPD (`/gdpr/erasure`), telemetría (`/health`, `/ready`, `/metrics`, `/graph`) y diagnóstico administrativo (`/admin/config`).
3. **Capa de orquestación (`src/enterprise_research_agent/graph/builder.py`):**
   - Grafo de estado en LangGraph con abanico paralelo (`Send`) y control de presupuesto determinista (`BudgetGuard`).
   - Flujo base: `router` -> ejecución paralela de herramientas (`execute_tool`) -> `fallback_tool` opcional si no hubo evidencia -> `fuse_evidence` -> `synthesize` -> `validate_citations` -> `repair_report` (si faltan o sobran citas) -> `plan_followup` (en `depth="deep"` cuando persisten lagunas y queda presupuesto).
   - El streaming SSE desacopla la ejecución del grafo mediante una cola asíncrona que recibe cada `AuditEvent` y emite eventos estructurados al cliente sin bloquear los nodos.
4. **Capa de herramientas y recuperación (`tools/`, `rag/`, `mcp_server/`):**
   - Protocolo común `ResearchTool` y registro extensible (`tools/registry.py`) con fuentes integradas (`sql_query`, `rag`, `web_search`, `mcp`, `confluence`) más plugins por *entry points* o configuración (`EXTRA_TOOL_FACTORIES`).
   - Pipeline RAG híbrido (`rag/ingestion.py`, `rag/embeddings.py`, `rag/store.py`, `rag/reranker.py`, `rag/retriever.py`) con soporte en memoria o PostgreSQL `pgvector`.
5. **Capa de persistencia y cumplimiento (`storage/`):**
   - `RunStore` (`SQLiteRunStore` por defecto o `PostgresRunStore` cuando `DATABASE_URL` está configurado) con retención configurable (`RUN_RETENTION_DAYS`), exportación en Markdown/JSON/PDF y borrado coordinado por titular (`data_subject_id`).
   - `ConversationStore` en memoria indexado por `(tenant_id, conversation_id)` con límite deslizante de turnos (`CONVERSATION_MAX_TURNS`).
6. **Capa de observabilidad y trazabilidad (`observability/`):**
   - Correlación por `trace_id` entre spans OpenTelemetry (`tracing.py`), LangSmith opcional, métricas Prometheus (`/metrics`, `metrics.py`), estimación de coste por modelo (`pricing.py`), redacción automática de secretos (`audit.py`) y persistencia duradera de auditoría (`sink.py`: fichero JSONL rotado o SQLite con retención).

---

## 2. Registros de Decisiones de Arquitectura (ADRs)

### ADR-001: Aislamiento multi-tenant *fail-closed* de extremo a extremo

* **Estado:** Aceptado.
* **Contexto:** Un agente corporativo consulta fuentes heterogéneas (SQL, documentos internos, MCP, historial de ejecuciones y memoria de conversación). Una sola consulta sin filtro o una redirección de `tenant_id` en el cuerpo HTTP expondría datos confidenciales de otro cliente.
* **Decisión:**
  1. **Identidad autoritativa en la frontera HTTP (`api/auth.py`, `api/app.py`):** cuando la autenticación está activa, el `tenant_id` efectivo proviene siempre del `AuthPrincipal` verificado. Si una petición de rol `user` solicita explícitamente otro `tenant_id`, se rechaza con HTTP `403`.
  2. **Defensa en AST SQL (`security/sql_guard.py`, `tools/sql.py`):** para toda tabla configurada en `tenant_scoped_tables` (`sales`, `customers`), `SQLGuard` exige o inyecta en el AST una conjunción de nivel superior `tabla.tenant_id = :tenant_id` (inmune a `OR 1=1`), prohíbe parámetros posicionales y sobreescribe cualquier `tenant_id` aportado por el llamador con el parámetro autoritativo.
  3. **Aislamiento en RAG y MCP (`rag/store.py`, `security/mcp_policy.py`, `mcp_server/fixtures.py`):** cada chunk almacena `tenant_id` y toda búsqueda filtra antes de puntuar; `ToolPolicy.authorize_call` bloquea llamadas MCP o Confluence cuyo argumento `tenant_id` discrepe de `expected_tenant_id`; `filter_records_by_tenant` devuelve lista vacía si `tenant_id` es `None`.
  4. **Aislamiento en persistencia (`storage/runs.py`, `storage/conversations.py`):** las lecturas, exportaciones, borrados y turnos de conversación se indexan y filtran siempre por `tenant_id`.
* **Alternativas consideradas:**
  - *Confiar en instrucciones de prompt para filtrar por tenant:* descartado por ser vulnerable a *prompt injection*.
  - *Instancias físicas de base de datos por tenant:* descartado para esta versión por sobrecoste operativo frente a un modelo lógico *fail-closed* verificable con tests.
* **Consecuencias:** Ningún nodo ni herramienta puede recuperar datos de un tenant no autorizado aunque el modelo genere consultas malformadas o manipuladas. Toda nueva herramienta o almacén debe aceptar y propagar `tenant_id` explícitamente.

---

### ADR-002: Gobernanza determinista de herramientas (`ToolPolicy`, `SQLGuard` y registro extensible)

* **Estado:** Aceptado.
* **Contexto:** Conectar un agente a servidores MCP (locales o remotos por Streamable HTTP), bases SQL con generación NL-to-SQL y conectores externos abre vectores de *Shadow MCP*, *Excessive Agency*, *Tool Poisoning* e inyección SQL.
* **Decisión:**
  1. **`ToolPolicy` obligatoria (`security/mcp_policy.py`):** antes de exponer o invocar una herramienta MCP o Confluence, el descriptor se valida contra lista blanca (`allowed_tools`), política de solo lectura (`read_only=True`, `destructive=False`, bloqueo de prefijos de escritura como `delete_`, `drop_`, `exec_`) e inspección de `description` e `input_schema` contra patrones de envenenamiento.
  2. **`SQLGuard` por AST + motor read-only (`security/sql_guard.py`, `tools/sql.py`):** tanto las plantillas como las consultas generadas por NL-to-SQL se analizan con `sqlglot`. Solo se permite una única sentencia `SELECT` o `WITH ... SELECT` sin comentarios, sin nodos DML/DDL/PRAGMA/ATTACH (incluso dentro de CTEs), sin funciones peligrosas ni acceso multi-esquema, con lista blanca de tablas y `LIMIT` acotado. SQLite se abre además con `PRAGMA query_only = ON`.
  3. **Extensibilidad gobernada (`tools/registry.py`, `schemas/research.py`):** `ToolName` acepta nombres validados por patrón para permitir plugins vía *entry points* (`enterprise_research_agent.tools`), `EXTRA_TOOL_FACTORIES` o `register_tool_factory`, manteniendo el mismo contrato `ResearchTool` y el presupuesto del grafo.
* **Alternativas consideradas:**
  - *Validación basada en expresiones regulares sobre SQL:* descartado por facilidad de evasión mediante CTEs, subconsultas y espacios/comentarios.
  - *Permitir herramientas MCP descubiertas dinámicamente sin lista blanca:* descartado porque habilita *Shadow MCP* en servidores remotos comprometidos.
* **Consecuencias:** Las capacidades de investigación quedan restringidas de forma determinista a lectura segura. Cualquier nuevo conector remoto (por ejemplo `RemoteMCPBackend` sobre `MCP_SERVER_URL`) hereda automáticamente las mismas comprobaciones antes de ejecutarse.

---

### ADR-003: Presupuestos deterministas y contención de costes (`BudgetGuard` y resiliencia LLM)

* **Estado:** Aceptado.
* **Contexto:** Los agentes con reintentos, reparación de citas, *fan-out* paralelo e investigación multi-ronda pueden entrar en bucles o disparar el consumo de tokens (*Denial-of-Wallet*).
* **Decisión:**
  1. **Cuatro límites ortogonales en `BudgetGuard` (`security/budget_guard.py`):**
     - `MAX_AGENT_STEPS` (mínimo `4`, por defecto `8`): cuenta exclusivamente etapas secuenciales del grafo (`router`, `fuse_evidence`, `synthesize`, `validate_citations`, reparaciones y rondas adicionales), evitando que activar varias herramientas en paralelo agote los pasos del pipeline.
     - `MAX_TOOLS_PER_QUERY` (por defecto `4`): gobierna el número total de invocaciones de herramientas.
     - `MAX_TOKENS_BUDGET` (por defecto `16000`): suma `input_tokens + output_tokens` acumulados tras cada llamada al LLM.
     - `DEEP_RESEARCH_MAX_ROUNDS` (por defecto `2`): limita las rondas del modo `depth="deep"`.
  2. **Comprobación preventiva antes de iterar:** `can_afford_next_round()` verifica simultáneamente los cuatro techos antes de lanzar una segunda ronda profunda; si alguno se agotaría, detiene la iteración limpiamente (`deep_research_stopped`) devolviendo el informe ya validado en lugar de fallar.
  3. **Resiliencia y contabilidad de costes (`llm/resilience.py`, `observability/pricing.py`):** las llamadas a proveedores externos aplican timeout (`LLM_TIMEOUT_SECONDS`) y reintentos acotados con backoff exponencial (`LLM_MAX_RETRIES`), registrando el coste estimado en USD a partir de la tabla configurable `MODEL_PRICING_JSON`.
* **Alternativas consideradas:**
  - *Contador único mezclando pasos de grafo e invocaciones paralelas:* descartado porque impedía usar 4 o 6 fuentes en paralelo con presupuestos razonables (corregido en el ajuste de `MAX_AGENT_STEPS` vs `MAX_TOOLS_PER_QUERY`).
* **Consecuencias:** Toda ejecución tiene un límite superior predecible de latencia y coste. Los excesos se comunican de forma explícita mediante `BudgetExceededError` (HTTP `429` en la API y código `2` en CLI).

---

### ADR-004: Recuperación híbrida RRF, embeddings intercambiables y borrado verificable RGPD Art. 17

* **Estado:** Aceptado.
* **Contexto:** Las consultas corporativas combinan lenguaje natural (beneficiado por similitud semántica) con identificadores exactos como `COMP-2026-01`, `TKT-401` o `Art. 50` (beneficiados por búsqueda léxica). Al mismo tiempo, el RGPD Art. 17 exige suprimir datos personales por titular de forma demostrable.
* **Decisión:**
  1. **Fusión híbrida Reciprocal Rank Fusion (`rag/store.py`):** tanto `InMemoryHybridStore` como `PgVectorStore` combinan ranking léxico (IDF/FTS) y ranking vectorial mediante RRF (`1 / (k + rank)`, configurable con `RAG_RRF_K=60`), con opción de segunda pasada de reordenación (`RAG_RERANK_ENABLED`, `rag/reranker.py`).
  2. **Embeddings intercambiables (`rag/embeddings.py`):** contrato `EmbeddingProvider` con implementación `hash` determinista por defecto (cero red en CI y pruebas), `openai` para APIs remotas y `local` (`sentence-transformers`) para ejecución local.
  3. **Borrado físico verificable (`rag/store.py`, `storage/runs.py`, `api/app.py`):** cada documento y chunk transporta `data_subject_id`. `POST /gdpr/erasure` elimina los chunks en el almacén vectorial (compactando o reindexando índices HNSW en `pgvector`), purga las ejecuciones asociadas en `RunStore`, verifica ausencia posterior y devuelve un recibo `ErasureRecord` firmado con marca temporal y emitido como evento `gdpr_erasure`.
* **Alternativas consideradas:**
  - *Borrado lógico (`deleted=true`) sin purga física:* descartado porque mantiene los embeddings e información personal en disco y en los índices vectoriales.
* **Consecuencias:** La pila RAG funciona sin dependencias externas en pruebas y escala a `pgvector` en producción manteniendo el mismo contrato híbrido y garantías de privacidad.

---

### ADR-005: Modo `depth="deep"` multi-ronda y validación determinista de citas `[E#]`

* **Estado:** Aceptado.
* **Contexto:** Preguntas complejas que cruzan finanzas, regulación y soporte técnico suelen dejar lagunas en una sola pasada de búsqueda. Por otro lado, los modelos generativos pueden citar identificadores inexistentes u omitir fuentes clave.
* **Decisión:**
  1. **Validador determinista y bucle de reparación (`services/citations.py`, `graph/builder.py`):** tras `synthesize`, el nodo `validate_citations` comprueba que todas las referencias `[E#]` del resumen y hallazgos correspondan a evidencias realmente recuperadas y aparezcan en `cited_evidence_ids`. Si detecta defectos y queda presupuesto, invoca `repair_report` con la lista exacta de `CitationIssue`.
  2. **Segunda ronda dirigida por lagunas (`plan_followup`):** cuando el usuario solicita `depth="deep"`, `router` descompone la consulta en 2 a 4 `sub_questions`. Si tras validar la primera ronda el informe conserva `limitations` y `BudgetGuard.can_afford_next_round()` lo autoriza, `plan_followup` formula subconsultas dirigidas a cubrir esas lagunas, fusiona la nueva evidencia con la previa y vuelve a sintetizar y validar.
* **Alternativas consideradas:**
  - *Bucle ReAct abierto sin límite de rondas:* descartado por impredecibilidad en latencia, coste y dificultad de auditoría.
* **Consecuencias:** El modo `standard` mantiene baja latencia (una pasada) y `deep` ofrece cobertura analítica ampliada manteniendo determinismo en las citas y tope estricto de rondas.

---

### ADR-006: Frontera de seguridad del frontend, contrato OpenAPI y diseño offline-first

* **Estado:** Aceptado.
* **Contexto:** El frontend muestra texto proveniente de fuentes externas no confiables (`external_untrusted`) y gestiona credenciales de acceso empresarial. Además, mantener dos modelos de datos manuales entre FastAPI y React provoca roturas silenciosas.
* **Decisión:**
  1. **Tipos generados desde OpenAPI (`frontend/scripts/gen-api.mjs`):** el esquema `frontend/openapi.json` y los tipos `frontend/src/api/schema.d.ts` se exportan directamente desde `app.openapi()` sin levantar servidores externos, verificando compatibilidad en CI con `tsc -b --noEmit`.
  2. **Cero persistencia de credenciales en el navegador (`AuthContext.tsx`, `PreferencesContext.tsx`):** JWT, API keys, idioma y tema residen exclusivamente en memoria de React (`localStorage` y `sessionStorage` permanecen vacíos).
  3. **Renderizado seguro y CSP estricta (`ReportViewer.tsx`, `frontend/nginx.conf`):** el Markdown se procesa con `react-markdown` + `rehype-sanitize`, prohibiendo `dangerouslySetInnerHTML` (auditado por test unitario). Nginx sin privilegios sirve los estáticos con `Content-Security-Policy` sin `unsafe-inline` para scripts y proxy `/api/` con `proxy_buffering off` para SSE.
* **Alternativas consideradas:**
  - *Guardar JWT en `localStorage` para persistir sesión entre recargas:* descartado porque cualquier vulnerabilidad XSS en una dependencia permitiría exfiltrar el token inmediatamente.
* **Consecuencias:** La seguridad del cliente se refuerza por defecto y cualquier cambio en los esquemas FastAPI se detecta en compilación antes de fusionar un PR.
