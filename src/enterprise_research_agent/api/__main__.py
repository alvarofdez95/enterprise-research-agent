"""Run the FastAPI server locally with uvicorn."""

import os

import uvicorn

from enterprise_research_agent.config import get_settings
from enterprise_research_agent.observability import configure_json_logging


def main() -> None:
    """Start the HTTP API server."""
    settings = get_settings()
    configure_json_logging(settings.log_level)
    host = os.getenv("API_HOST", "127.0.0.1")
    port = int(os.getenv("API_PORT", "8000"))
    uvicorn.run("enterprise_research_agent.api.app:app", host=host, port=port)


if __name__ == "__main__":
    main()
