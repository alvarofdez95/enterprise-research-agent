"""FastAPI HTTP interface for Enterprise Research Agent."""

from enterprise_research_agent.api.app import app, create_app
from enterprise_research_agent.api.auth import (
    APIKeyRecord,
    AuthenticationError,
    AuthorizationError,
    AuthPrincipal,
    AuthService,
    hash_api_key,
    issue_jwt,
    verify_jwt,
)
from enterprise_research_agent.api.middleware import RateLimitDecision, TenantRateLimiter
from enterprise_research_agent.api.schemas import (
    ErrorDetail,
    ErrorResponse,
    GraphStructureResponse,
    HealthResponse,
    ResearchRequest,
    ResearchResponse,
)

__all__ = [
    "APIKeyRecord",
    "AuthPrincipal",
    "AuthService",
    "AuthenticationError",
    "AuthorizationError",
    "ErrorDetail",
    "ErrorResponse",
    "GraphStructureResponse",
    "HealthResponse",
    "RateLimitDecision",
    "ResearchRequest",
    "ResearchResponse",
    "TenantRateLimiter",
    "app",
    "create_app",
    "hash_api_key",
    "issue_jwt",
    "verify_jwt",
]
