"""Server-side bearer-token RBAC verification for the regagent FastMCP server.

Never trusts role or min_role arguments passed by an LLM or client tool payload;
caller clearance is always derived strictly server-side from verified bearer tokens.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, get_args

import jwt
from fastmcp.server.auth import AccessToken, TokenVerifier, require_roles
from fastmcp.server.dependencies import get_access_token
from jwt import InvalidTokenError

from regagent.config import Settings
from regagent.schemas import Role

VALID_ROLES: tuple[Role, ...] = get_args(Role)
MIN_JWT_SECRET_BYTES = 32
MIN_STATIC_TOKEN_BYTES = 16
DEFAULT_JWT_ISSUER = "regagent-mcp"
DEFAULT_JWT_AUDIENCE = "regagent-mcp"


@dataclass(frozen=True)
class StaticTokenIdentity:
    """Server-side identity bound to a configured static bearer token."""

    subject: str
    role: Role
    scopes: tuple[str, ...] = ("read",)


@dataclass(frozen=True)
class CallerRbacContext:
    """Verified server-side RBAC clearance derived strictly from the active bearer token."""

    subject: str
    role: Role
    allowed_roles: tuple[Role, ...]
    scopes: tuple[str, ...]


def allowed_roles_for_role(role: str) -> tuple[Role, ...]:
    """Map caller clearance to the exhaustive set of permitted `min_role` payloads."""
    if role == "analyst":
        return ("analyst",)
    if role == "compliance_officer":
        return ("analyst", "compliance_officer")
    raise PermissionError(f"Unsupported RBAC role {role!r}; expected one of {VALID_ROLES}.")


def filter_hits_by_role(
    hits: Sequence[dict[str, Any]],
    allowed_roles: Sequence[str],
) -> list[dict[str, Any]]:
    """Defense-in-depth post-filter dropping any hit outside `allowed_roles`."""
    allowed = set(allowed_roles)
    return [dict(h) for h in hits if str(h.get("min_role") or "analyst") in allowed]


def issue_rbac_jwt(
    *,
    subject: str,
    role: Role,
    secret: str,
    expires_in_seconds: int = 3600,
    scopes: Sequence[str] = ("read",),
    issuer: str = DEFAULT_JWT_ISSUER,
    audience: str = DEFAULT_JWT_AUDIENCE,
    issued_at: int | None = None,
    allow_expired: bool = False,
) -> str:
    """Mint an HS256-signed JWT carrying strict `sub`, `role`, `iss`, `aud`, `iat`, `exp`, and `jti` claims."""
    if not isinstance(subject, str) or not subject.strip():
        raise ValueError("JWT subject must be a non-empty string.")
    clean_subject = subject.strip()
    if role not in VALID_ROLES:
        raise ValueError(f"Invalid role {role!r}; expected one of {VALID_ROLES}")
    clean_secret = secret.strip()
    if len(clean_secret.encode("utf-8")) < MIN_JWT_SECRET_BYTES:
        raise ValueError(f"HS256 JWT secret must be at least {MIN_JWT_SECRET_BYTES} bytes.")
    if isinstance(expires_in_seconds, bool) or not isinstance(expires_in_seconds, int):
        raise TypeError("JWT expires_in_seconds must be an integer, not a boolean.")
    ttl = expires_in_seconds
    if not allow_expired and not (1 <= ttl <= 86400):
        raise ValueError("JWT expires_in_seconds must be between 1 and 86400 seconds.")
    if allow_expired and ttl > 86400:
        raise ValueError("JWT expires_in_seconds must not exceed 86400 seconds.")
    if isinstance(scopes, (str, bytes)) or not all(isinstance(s, str) and s.strip() for s in scopes):
        raise ValueError("JWT scopes must be a sequence of non-empty strings.")
    now = int(time.time()) if issued_at is None else int(issued_at)
    payload = {
        "sub": clean_subject,
        "role": role,
        "scopes": [s.strip() for s in scopes],
        "iss": issuer,
        "aud": audience,
        "jti": uuid.uuid4().hex,
        "iat": now,
        "exp": now + ttl,
    }
    return jwt.encode(payload, clean_secret, algorithm="HS256")


def parse_static_tokens_json(
    raw_json: str,
    *,
    min_token_bytes: int = MIN_STATIC_TOKEN_BYTES,
) -> dict[str, StaticTokenIdentity]:
    """Parse `REGAGENT_MCP_TOKENS` JSON mapping `{token: {subject, role, scopes}}`."""
    if not raw_json or not raw_json.strip():
        return {}
    try:
        parsed = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid REGAGENT_MCP_TOKENS JSON: {exc.msg}") from exc
    if not isinstance(parsed, Mapping):
        raise TypeError("REGAGENT_MCP_TOKENS must be a JSON object mapping tokens to identity specs.")

    out: dict[str, StaticTokenIdentity] = {}
    for token_val, entry in parsed.items():
        if not isinstance(token_val, str) or not token_val.strip():
            raise ValueError("Static bearer token keys in REGAGENT_MCP_TOKENS must be non-empty strings.")
        cleaned_token = token_val.strip()
        if min_token_bytes > 0 and len(cleaned_token.encode("utf-8")) < min_token_bytes:
            raise ValueError(
                f"Static bearer tokens in REGAGENT_MCP_TOKENS must be at least {min_token_bytes} bytes."
            )
        if not isinstance(entry, Mapping) or "role" not in entry:
            raise ValueError("Each static token entry in REGAGENT_MCP_TOKENS must be a mapping with 'role'.")
        role = str(entry["role"])
        if role not in VALID_ROLES:
            raise ValueError(f"Invalid role {role!r} in static token configuration")
        raw_sub = entry.get("subject")
        if raw_sub is None:
            subject = "static-client"
        elif isinstance(raw_sub, str) and raw_sub.strip():
            subject = raw_sub.strip()
        else:
            raise ValueError("Static token 'subject' in REGAGENT_MCP_TOKENS must be a non-empty string.")
        raw_scopes = entry["scopes"] if "scopes" in entry and entry["scopes"] is not None else ("read",)
        if isinstance(raw_scopes, str):
            scopes = (raw_scopes,)
        elif isinstance(raw_scopes, (list, tuple, set)) and all(isinstance(s, str) for s in raw_scopes):
            scopes = tuple(raw_scopes)
        else:
            raise ValueError("Static token 'scopes' in REGAGENT_MCP_TOKENS must be a string or list of strings.")
        out[cleaned_token] = StaticTokenIdentity(
            subject=subject,
            role=role,  # type: ignore[arg-type]
            scopes=scopes,
        )
    return out


class BearerRbacTokenVerifier(TokenVerifier):
    """Fail-closed FastMCP bearer verifier enforcing HS256 JWTs (`exp`, `iat`, `aud`, `iss`) & SHA-256 static tokens."""

    def __init__(
        self,
        *,
        jwt_secret: str | None = None,
        issuer: str = DEFAULT_JWT_ISSUER,
        audience: str = DEFAULT_JWT_AUDIENCE,
        clock_skew_seconds: int = 0,
        static_tokens: Mapping[str, StaticTokenIdentity] | None = None,
        required_scopes: list[str] | None = None,
        base_url: str | None = None,
        require_configured: bool = False,
    ) -> None:
        super().__init__(base_url=base_url, required_scopes=required_scopes)
        if jwt_secret is not None and jwt_secret != "":
            jwt_secret = jwt_secret.strip()
            if len(jwt_secret.encode("utf-8")) < MIN_JWT_SECRET_BYTES:
                raise ValueError(f"HS256 JWT secret must be at least {MIN_JWT_SECRET_BYTES} bytes.")
        self._jwt_secret = jwt_secret or ""
        self._issuer = issuer
        self._audience = audience
        self._clock_skew_seconds = max(0, int(clock_skew_seconds))
        self._static_by_digest: dict[str, StaticTokenIdentity] = {}
        for raw_token, identity in (static_tokens or {}).items():
            cleaned_tok = (raw_token or "").strip()
            if not cleaned_tok:
                continue
            digest = hashlib.sha256(cleaned_tok.encode("utf-8")).hexdigest()
            self._static_by_digest[digest] = identity
        if require_configured and not self.has_auth_configured:
            raise ValueError(
                "No MCP authentication configured: set REGAGENT_MCP_JWT_SECRET (>=32 bytes) "
                "and/or REGAGENT_MCP_TOKENS before starting the server."
            )

    @property
    def has_auth_configured(self) -> bool:
        """Return True if at least one JWT secret or static bearer token is active."""
        return bool(self._jwt_secret or self._static_by_digest)

    @classmethod
    def from_settings(
        cls,
        settings: Settings | None = None,
        *,
        require_configured: bool = False,
    ) -> BearerRbacTokenVerifier:
        cfg = settings or Settings()
        static = parse_static_tokens_json(cfg.mcp_tokens_json)
        return cls(
            jwt_secret=cfg.mcp_jwt_secret,
            issuer=cfg.mcp_jwt_issuer,
            audience=cfg.mcp_jwt_audience,
            clock_skew_seconds=cfg.mcp_jwt_clock_skew_seconds,
            static_tokens=static,
            require_configured=require_configured,
        )

    def _verify_static(self, token: str) -> AccessToken | None:
        if not self._static_by_digest:
            return None
        token_digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        matched_identity: StaticTokenIdentity | None = None
        for stored_digest, identity in self._static_by_digest.items():
            if hmac.compare_digest(token_digest, stored_digest):
                matched_identity = identity
        if matched_identity is None:
            return None
        allowed = list(allowed_roles_for_role(matched_identity.role))
        return AccessToken(
            token=token,
            client_id=matched_identity.subject,
            subject=matched_identity.subject,
            scopes=list(matched_identity.scopes),
            claims={"role": matched_identity.role, "allowed_roles": allowed},
        )

    def _verify_jwt(self, token: str) -> AccessToken | None:
        if not self._jwt_secret:
            return None
        try:
            claims = jwt.decode(
                token,
                self._jwt_secret,
                algorithms=["HS256"],
                issuer=self._issuer,
                audience=self._audience,
                leeway=self._clock_skew_seconds,
                options={"require": ["sub", "exp", "iat", "aud", "iss"]},
            )
        except InvalidTokenError:
            return None

        role = str(claims.get("role") or "")
        if role not in VALID_ROLES:
            return None
        raw_sub = claims.get("sub")
        if not isinstance(raw_sub, str):
            return None
        subject = raw_sub.strip()
        if not subject:
            return None
        if "scopes" in claims and claims["scopes"] is not None:
            raw_scopes = claims["scopes"]
            if isinstance(raw_scopes, str):
                scopes = [raw_scopes] if raw_scopes.strip() else []
            elif isinstance(raw_scopes, list) and all(isinstance(s, str) for s in raw_scopes):
                scopes = list(raw_scopes)
            else:
                return None
        else:
            scopes = ["read"]
        exp = int(claims["exp"])
        allowed = list(allowed_roles_for_role(role))
        return AccessToken(
            token=token,
            client_id=subject,
            subject=subject,
            scopes=scopes,
            expires_at=exp,
            claims={**claims, "role": role, "allowed_roles": allowed},
        )

    async def verify_token(self, token: str) -> AccessToken | None:
        if not token or not token.strip():
            return None
        static_hit = self._verify_static(token)
        if static_hit is not None:
            return static_hit
        return self._verify_jwt(token)


def _extract_role_claim(claims: Mapping[str, Any]) -> Iterable[str]:
    role = claims.get("role")
    return [str(role)] if role else []


REQUIRE_COMPLIANCE_OFFICER = require_roles("compliance_officer", extract=_extract_role_claim)


def resolve_caller_rbac(token: AccessToken | None = None) -> CallerRbacContext:
    """Resolve verified caller RBAC freshly on each request; fails closed without valid role."""
    active = token if token is not None else get_access_token()
    if active is None:
        raise PermissionError("Unauthenticated MCP request rejected (missing bearer token).")
    role = str(active.claims.get("role") or "")
    if role not in VALID_ROLES:
        raise PermissionError(f"Caller token carries invalid RBAC role {role!r}.")
    allowed = allowed_roles_for_role(role)
    return CallerRbacContext(
        subject=str(active.subject or active.client_id),
        role=role,  # type: ignore[arg-type]
        allowed_roles=allowed,
        scopes=tuple(active.scopes or ()),
    )
