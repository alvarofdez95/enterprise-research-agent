"""Application settings."""

from pydantic_settings import BaseSettings
from typing import Optional

class Settings(BaseSettings):
    """Application settings."""
    
    # LLM
    anthropic_api_key: str
    openai_api_key: Optional[str] = None
    
    # Database
    database_url: str
    
    # Search
    brave_search_api_key: Optional[str] = None
    
    # Observability
    langsmith_api_key: Optional[str] = None
    langsmith_project: str = "enterprise-research-agent"
    
    # Agent Configuration
    max_tools_per_query: int = 3
    web_search_results: int = 5
    rag_top_k: int = 5
    
    class Config:
        env_file = ".env"
        case_sensitive = False

settings = Settings()
