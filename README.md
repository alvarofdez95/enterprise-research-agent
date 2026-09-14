# Enterprise Research Agent

Un agente inteligente que responde preguntas complejas combinando múltiples fuentes de información: búsqueda web, recuperación de documentos internos (RAG), consultas SQL y herramientas vía MCP.

## Problema

Las empresas a menudo necesitan responder preguntas que requieren información de múltiples fuentes:
- ¿Cuál es el estado actual del mercado? (web)
- ¿Qué datos tenemos sobre nuestros clientes? (base de datos)
- ¿Qué dice nuestra documentación interna? (RAG)
- ¿Cómo integramos con nuestros sistemas? (MCP)

Hacer esto manualmente es lento, propenso a errores y no escala.

## Solución

Este agente:
1. Recibe una pregunta en lenguaje natural
2. Decide qué fuentes consultar (web, SQL, RAG, MCP)
3. Ejecuta las consultas en paralelo donde sea posible
4. Sintetiza los resultados en un informe coherente con citas

## Qué demuestra este proyecto

- **Orquestación compleja:** routing dinámico de queries a múltiples herramientas
- **Integración multi-fuente:** web + base de datos + documentos + APIs
- **Criterio técnico:** no solo "conectar un LLM a una API", sino decidir *qué* conectar y cuándo
- **Producción-ready:** evaluación, observabilidad, tests

## Arquitectura

```
Query
  ↓
Router (decide qué herramientas usar)
  ↓
  ├─→ Web Search Tool
  ├─→ SQL Query Engine
  ├─→ RAG Retriever
  └─→ MCP Client
  ↓
Synthesizer (combina resultados)
  ↓
Final Report (con citas)
```

## Stack

- **Orquestación:** LangGraph
- **LLM:** Anthropic Claude
- **RAG:** LangChain, vector store (pgvector/Pinecone)
- **SQL:** SQLAlchemy, PostgreSQL
- **Integración:** MCP (Model Context Protocol)
- **Observabilidad:** LangSmith
- **Testing:** pytest

## Instalación

### Requisitos previos
- Python 3.10+
- PostgreSQL (opcional, para SQL queries)
- Claves API: Anthropic, Brave Search (opcional)

### Setup

```bash
# 1. Clonar el repo
git clone https://github.com/alvaropenk/enterprise-research-agent.git
cd enterprise-research-agent

# 2. Crear entorno virtual
python -m venv venv
source venv/bin/activate  # En Windows: venv\Scripts\activate

# 3. Instalar dependencias
pip install -r requirements.txt

# 4. Configurar variables de entorno
cp .env.example .env
# Editar .env con tus API keys
```

## Uso

### Como script

```bash
python main.py "¿Cuáles son las últimas tendencias en IA?"
```

### Como módulo

```python
import asyncio
from main import main

result = asyncio.run(main("¿Cuáles son nuestros clientes más grandes?"))
print(result)
```

### Como API (opcional)

```bash
# Requiere instalación adicional: pip install fastapi uvicorn
python api.py
# Visita http://localhost:8000/docs
```

## Evaluación

El proyecto incluye un pipeline de evaluación que mide:

| Métrica | Descripción |
| --- | --- |
| **Accuracy** | % de preguntas respondidas correctamente |
| **Retrieval Recall** | % de documentos relevantes recuperados |
| **Tool Success Rate** | % de llamadas a herramientas que no fallaron |
| **Latency** | Tiempo medio de respuesta |
| **Cost** | Coste medio por query |

```bash
# Ejecutar evaluación
python -m evaluation.metrics
```

Ejemplo de resultados:
```
Accuracy:          91%
Retrieval Recall:  94%
Tool Success:      97%
Latency:           2.2s
Cost/query:        $0.02
```

## Limitaciones

- Las respuestas son tan buenas como la calidad de los datos en las fuentes
- El web scraping puede estar limitado por robots.txt
- La base de datos SQL solo puede consultar lo que autorices
- El coste puede crecer rápidamente con queries complejas

## Roadmap

- [ ] Soporte para más idiomas en RAG
- [ ] Caché de resultados frecuentes
- [ ] Feedback humano en el bucle (RLHF)
- [ ] Despliegue en AWS con auto-scaling
- [ ] Dashboard de métricas y costes

## Contribuciones

Las contribuciones son bienvenidas. Por favor:
1. Haz fork del repo
2. Crea una rama para tu feature (`git checkout -b feature/amazing-feature`)
3. Commit tus cambios (`git commit -m 'Add amazing feature'`)
4. Push a la rama (`git push origin feature/amazing-feature`)
5. Abre un Pull Request

## Licencia

MIT License — ver `LICENSE` para más detalles.

## Contacto

**Álvaro Fernández Carrasco**
- Email: alvaropenk@gmail.com
- LinkedIn: [tu-perfil]
- GitHub: @alvaropenk

## Referencias y recursos

- [LangGraph Documentation](https://python.langchain.com/en/latest/modules/agents/agent_types/langgraph.html)
- [Anthropic Claude API](https://docs.anthropic.com/)
- [Model Context Protocol](https://modelcontextprotocol.io/)
