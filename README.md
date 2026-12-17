# Enterprise Research Agent

Agente de investigación empresarial diseñado para responder preguntas complejas combinando múltiples fuentes de información (RAG interno, SQL seguro, búsqueda web y herramientas MCP), devolviendo informes estructurados con citas verificables y controles de seguridad explícitos.

## Arquitectura objetivo

```text
User Query
  |
  v
Router (structured output -> multi-tool plan)
  |
  +--> Web Search Tool (Protocol: stub / Brave / Tavily)
  +--> Safe SQL Tool (read-only + AST guard)
  +--> RAG Retriever (metadata-aware: memory / pgvector)
  +--> MCP Client (allow-listed business tools)
  |
  v
Evidence Fusion & Deduplication
  |
  v
Report Synthesis + Deterministic Citation Validator [E#]
```

## Principios de diseño

* **Offline-first y testeable:** la configuración por defecto (`mock`, `stub`, `memory`) permite ejecutar tests y pruebas locales sin claves externas ni coste de API.
* **Desacoplamiento por protocolos:** cambiar de proveedor LLM, motor de búsqueda o base vectorial es un cambio de configuración, no de lógica de negocio.
* **Seguridad como frontera explícita:** credenciales protegidas con `SecretStr`, límites configurables de pasos y presupuesto de tokens, y separación clara de políticas de acceso (SQL, herramientas MCP, aislamiento de metadatos en RAG).

## Estado del proyecto (construcción incremental)

- [x] **Paso 1:** Estructura `src/`, gestión con `uv`, configuración Pydantic v2 (*lazy* + `SecretStr`), CLI de diagnóstico y CI en GitHub Actions (`ruff`, `mypy`, `pytest`).
- [x] **Paso 2:** Esquemas de dominio (`ResearchPlan`, `Evidence`, `ResearchReport`) y protocolo `LLMClient` (`MockLLM`, `AnthropicLLM`, `OpenAICompatibleLLM` y fábrica).
- [x] **Paso 3:** Orquestación LangGraph con ejecución paralela multi-fuente (`Send`), fusión de evidencias con etiquetas de confianza y validador determinista de citas `[E#]`.
- [x] **Paso 4:** Pipeline RAG híbrido (`data/documents/` con metadatos `tenant_id` / `data_subject_id`, aislamiento multi-tenant, borrado RGPD Art. 17 verificable y adaptador opcional `pgvector`) + herramienta de búsqueda web (`Stub`, `Brave`, `Tavily`).
- [x] **Paso 5:** Políticas de seguridad (`SQLGuard` por AST + `ToolPolicy` contra *Shadow MCP*, *Excessive Agency* y *Tool Poisoning*), herramienta SQL de solo lectura (`SafeSQLTool`) y servidor MCP real con el SDK oficial v2 (`MCPServer` + `ToolAnnotations`).
- [x] **Paso 6:** Observabilidad JSON auditable con redacción de secretos (trazabilidad estilo AESIA), `BudgetGuard` contra consumo ilimitado (pasos/tokens), CLI con `--audit-logs` y API FastAPI (`POST /research`, `GET /health`, `GET /graph`).
- [ ] **Paso 7:** Dataset de evaluación con métricas reales medidas automáticamente y entorno Docker Compose (`pgvector`).

## Instalación y uso local

Requisitos previos: Python 3.12+ y [`uv`](https://docs.astral.sh/uv/).

```bash
# 1. Clonar el repositorio
git clone git@github.com:alvarofdez95/enterprise-research-agent.git
cd enterprise-research-agent

# 2. Instalar entorno y dependencias de desarrollo (modo offline por defecto)
uv sync

# Opcional: instalar SDKs externos o pgvector
# uv sync --extra anthropic
# uv sync --extra openai
# uv sync --extra pgvector
# uv sync --extra all

# 3. Verificar configuración activa (modo offline seguro por defecto)
uv run enterprise-research-agent --check-config

# 4. Ejecutar el grafo multi-fuente en modo offline (stubs deterministas)
uv run enterprise-research-agent "Compara ventas de 2025 con tendencias del mercado europeo y documentos internos"

# Salida estructurada en JSON (incluye plan, evidencias, citas validadas, tokens y audit_trail)
uv run enterprise-research-agent "Compara ventas con documentos internos" --json

# Arrancar API HTTP FastAPI (Swagger en http://127.0.0.1:8000/docs)
uv run enterprise-research-api
```

Si quieres activar proveedores externos más adelante, copia `.env.example` a `.env` y rellena únicamente las variables del proveedor seleccionado.

## Calidad y tests

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy src tests
uv run pytest --cov=enterprise_research_agent --cov-report=term-missing
```

## Licencia

MIT License. Ver [LICENSE](LICENSE) para más detalles.

## Contacto

**Álvaro Fernández Carrasco**

* Email: alvaropenk@gmail.com
* GitHub: [@alvarofdez95](https://github.com/alvarofdez95)
