"""FastMCP server with server-side bearer-token RBAC and zero-leak PII sinks."""
from regagent.mcp.auth import (
    REQUIRE_COMPLIANCE_OFFICER,
    VALID_ROLES,
    BearerRbacTokenVerifier,
    CallerRbacContext,
    StaticTokenIdentity,
    allowed_roles_for_role,
    filter_hits_by_role,
    issue_rbac_jwt,
    parse_static_tokens_json,
    resolve_caller_rbac,
)
from regagent.mcp.server import (
    InMemoryRegulationBackend,
    QdrantRegulationBackend,
    RegulationBackend,
    create_mcp_http_app,
    create_mcp_server,
)

__all__ = [
    "REQUIRE_COMPLIANCE_OFFICER",
    "VALID_ROLES",
    "BearerRbacTokenVerifier",
    "CallerRbacContext",
    "InMemoryRegulationBackend",
    "QdrantRegulationBackend",
    "RegulationBackend",
    "StaticTokenIdentity",
    "allowed_roles_for_role",
    "create_mcp_http_app",
    "create_mcp_server",
    "filter_hits_by_role",
    "issue_rbac_jwt",
    "parse_static_tokens_json",
    "resolve_caller_rbac",
]
