"""Bearer authentication (hashed API keys and HS256 JWTs) and tenant authorization."""

import base64
import hashlib
import hmac
import json
import re
import time
from collections.abc import Sequence
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from enterprise_research_agent.config import Settings

AuthRole = Literal["user", "admin"]
AuthMethod = Literal["api_key", "jwt"]

_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_VALID_ROLES: frozenset[str] = frozenset({"user", "admin"})


class AuthenticationError(ValueError):
    """Raised when a Bearer credential is missing, malformed, expired, or invalid."""


class AuthorizationError(PermissionError):
    """Raised when an authenticated principal attempts an unauthorized tenant action."""


class AuthPrincipal(BaseModel):
    """Immutable authenticated caller identity derived strictly from a verified token."""

    model_config = ConfigDict(frozen=True)

    subject: str = Field(min_length=1, max_length=128)
    tenant_id: str | None = Field(default=None, max_length=128)
    role: AuthRole = "user"
    auth_method: AuthMethod = "api_key"


class APIKeyRecord(BaseModel):
    """In-memory API key record storing only a 64-char SHA-256 hex digest, never plaintext."""

    model_config = ConfigDict(frozen=True)

    key_id: str = Field(min_length=1, max_length=128)
    key_hash: str
    tenant_id: str | None = Field(default=None, max_length=128)
    role: AuthRole = "user"

    @field_validator("key_hash")
    @classmethod
    def _validate_hex_sha256(cls, value: str) -> str:
        normalized = value.strip().removeprefix("sha256:").lower()
        if not _SHA256_HEX_RE.match(normalized):
            raise ValueError("key_hash must be a 64-character hexadecimal SHA-256 digest.")
        return normalized


def hash_api_key(raw_key: str, *, pepper: str | None = None) -> str:
    """Compute a deterministic SHA-256 (or HMAC-SHA256 when peppered) hex digest."""
    if not raw_key:
        raise ValueError("raw_key cannot be empty.")
    if pepper:
        return hmac.new(
            pepper.encode("utf-8"),
            raw_key.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def _normalize_tenant(raw: object) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValueError("tenant_id must be a string or null.")
    stripped = raw.strip()
    return stripped or None


def _normalize_role(raw: object) -> AuthRole:
    if raw is None:
        return "user"
    if not isinstance(raw, str) or raw not in _VALID_ROLES:
        raise ValueError("role must be 'user' or 'admin'.")
    return "admin" if raw == "admin" else "user"


def parse_api_key_records(
    raw_json: str,
    *,
    pepper: str | None = None,
) -> tuple[APIKeyRecord, ...]:
    """Parse API_AUTH_KEYS JSON array into immutable SHA-256 hashed APIKeyRecord tuples.

    Each item must specify:
      - key_id: unique identifier for audit logs
      - exactly one of 'key_hash' (64-char hex SHA-256) or 'key' (hashed immediately and discarded)
      - tenant_id: required non-empty string for non-admin keys, optional for 'admin'
      - role: 'user' (default) or 'admin'
    """
    try:
        parsed = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        raise ValueError("API_AUTH_KEYS must be valid JSON.") from exc

    if not isinstance(parsed, list):
        raise ValueError("API_AUTH_KEYS must be a JSON array of key records.")

    records: list[APIKeyRecord] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(parsed):
        if not isinstance(item, dict):
            raise ValueError(f"API_AUTH_KEYS entry at index {idx} must be a JSON object.")

        key_id_raw = item.get("key_id")
        if not isinstance(key_id_raw, str) or not key_id_raw.strip():
            raise ValueError(f"API_AUTH_KEYS entry at index {idx} requires a non-empty 'key_id'.")
        key_id = key_id_raw.strip()
        if key_id in seen_ids:
            raise ValueError(f"Duplicate key_id in API_AUTH_KEYS: '{key_id}'.")
        seen_ids.add(key_id)

        has_hash = "key_hash" in item and item["key_hash"] is not None
        has_raw = "key" in item and item["key"] is not None
        if has_hash == has_raw:
            raise ValueError(
                f"API_AUTH_KEYS entry '{key_id}' must provide exactly one of 'key_hash' or 'key'."
            )

        raw_material = item["key_hash"] if has_hash else item["key"]
        if not isinstance(raw_material, str) or not raw_material.strip():
            raise ValueError(f"API_AUTH_KEYS entry '{key_id}' has invalid key material.")

        key_hash = (
            raw_material.strip().removeprefix("sha256:").lower()
            if has_hash
            else hash_api_key(raw_material.strip(), pepper=pepper)
        )
        role = _normalize_role(item.get("role"))
        tenant_id = _normalize_tenant(item.get("tenant_id"))
        if role != "admin" and tenant_id is None:
            raise ValueError(
                f"Non-admin API keys must specify a non-empty tenant_id (key_id='{key_id}')."
            )

        records.append(
            APIKeyRecord(
                key_id=key_id,
                key_hash=key_hash,
                tenant_id=tenant_id,
                role=role,
            )
        )

    return tuple(records)


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    padding = "=" * (-len(segment) % 4)
    try:
        return base64.urlsafe_b64decode((segment + padding).encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise AuthenticationError("Malformed JWT encoding.") from exc


def issue_jwt(
    *,
    subject: str,
    tenant_id: str | None,
    role: AuthRole = "user",
    secret: str,
    ttl_seconds: int = 3600,
    issuer: str = "enterprise-research-agent",
    now: int | None = None,
) -> str:
    """Mint a signed HS256 JWT carrying subject, tenant_id, role, issuer, and expiration."""
    if not secret:
        raise ValueError("JWT secret must be non-empty.")
    if not subject.strip():
        raise ValueError("JWT subject must be non-empty.")
    if ttl_seconds <= 0:
        raise ValueError("ttl_seconds must be positive.")

    issued_at = int(time.time()) if now is None else now
    header = {"alg": "HS256", "typ": "JWT"}
    payload: dict[str, Any] = {
        "sub": subject.strip(),
        "tenant_id": tenant_id,
        "role": role,
        "iss": issuer,
        "iat": issued_at,
        "exp": issued_at + ttl_seconds,
    }
    header_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header_b64}.{payload_b64}.{_b64url_encode(sig)}"


def verify_jwt(
    token: str,
    *,
    secret: str,
    expected_issuer: str | None = "enterprise-research-agent",
    now: int | None = None,
) -> AuthPrincipal:
    """Verify an HS256 JWT signature, algorithm, issuer, expiration, and claims."""
    parts = token.split(".")
    if len(parts) != 3 or not parts[0] or not parts[1]:
        raise AuthenticationError("Invalid JWT structure.")

    header_b64, payload_b64, sig_b64 = parts
    try:
        header = json.loads(_b64url_decode(header_b64).decode("utf-8"))
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AuthenticationError("Malformed JWT payload.") from exc

    if not isinstance(header, dict) or header.get("alg") != "HS256":
        raise AuthenticationError("Unsupported JWT algorithm: HS256 required.")
    if not sig_b64:
        raise AuthenticationError("Missing JWT signature.")
    if not isinstance(payload, dict):
        raise AuthenticationError("Invalid JWT claims object.")

    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    expected_sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    provided_sig = _b64url_decode(sig_b64)
    if not hmac.compare_digest(expected_sig, provided_sig):
        raise AuthenticationError("Invalid JWT signature.")

    current_ts = int(time.time()) if now is None else now
    exp = payload.get("exp")
    if not isinstance(exp, int) or isinstance(exp, bool) or current_ts >= exp:
        raise AuthenticationError("JWT token has expired.")

    nbf = payload.get("nbf")
    if nbf is not None and (not isinstance(nbf, int) or isinstance(nbf, bool) or current_ts < nbf):
        raise AuthenticationError("JWT token is not yet valid.")

    if expected_issuer is not None and payload.get("iss") != expected_issuer:
        raise AuthenticationError("Invalid JWT issuer.")

    subject = payload.get("sub")
    if not isinstance(subject, str) or not subject.strip():
        raise AuthenticationError("JWT missing valid subject claim.")

    try:
        tenant_id = _normalize_tenant(payload.get("tenant_id"))
        role = _normalize_role(payload.get("role"))
    except ValueError as exc:
        raise AuthenticationError(f"Invalid JWT claim: {exc}") from exc

    if role != "admin" and tenant_id is None:
        raise AuthenticationError("Non-admin JWT must include a non-empty tenant_id claim.")

    return AuthPrincipal(
        subject=subject.strip(),
        tenant_id=tenant_id,
        role=role,
        auth_method="jwt",
    )


def extract_bearer_token(authorization: str | None) -> str:
    """Parse an HTTP Authorization: Bearer <token> header strictly."""
    if not authorization:
        raise AuthenticationError("Missing Authorization header.")
    parts = authorization.strip().split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise AuthenticationError("Authorization header must use 'Bearer <token>'.")
    return parts[1].strip()


class AuthService:
    """Authenticates Bearer credentials via hashed API keys and/or HS256 JWTs."""

    def __init__(
        self,
        *,
        api_keys: Sequence[APIKeyRecord] = (),
        pepper: str | None = None,
        jwt_secret: str | None = None,
        jwt_issuer: str = "enterprise-research-agent",
    ) -> None:
        self._api_keys: tuple[APIKeyRecord, ...] = tuple(api_keys)
        self._pepper = pepper
        self._jwt_secret = jwt_secret
        self._jwt_issuer = jwt_issuer

    @classmethod
    def from_settings(cls, settings: Settings) -> "AuthService":
        """Construct an AuthService from Settings without retaining plaintext API keys."""
        pepper = (
            settings.api_key_hash_pepper.get_secret_value()
            if settings.api_key_hash_pepper is not None
            else None
        )
        records = (
            parse_api_key_records(settings.api_auth_keys.get_secret_value(), pepper=pepper)
            if settings.api_auth_keys is not None
            else ()
        )
        jwt_secret = (
            settings.api_jwt_secret.get_secret_value()
            if settings.api_jwt_secret is not None
            else None
        )
        return cls(
            api_keys=records,
            pepper=pepper,
            jwt_secret=jwt_secret,
            jwt_issuer=settings.api_jwt_issuer,
        )

    @property
    def has_credentials_configured(self) -> bool:
        """Return True when at least one API key or JWT signing secret is configured."""
        return bool(self._api_keys) or bool(self._jwt_secret)

    def authenticate_header(self, authorization: str | None) -> AuthPrincipal:
        """Validate an HTTP Authorization header and resolve the authenticated principal."""
        token = extract_bearer_token(authorization)
        return self.authenticate_token(token)

    def authenticate_token(self, token: str) -> AuthPrincipal:
        """Verify a raw Bearer token via JWT (when 3-part) or constant-time hashed API key."""
        if not token:
            raise AuthenticationError("Empty bearer token.")

        if self._jwt_secret and token.count(".") == 2:
            try:
                return verify_jwt(
                    token,
                    secret=self._jwt_secret,
                    expected_issuer=self._jwt_issuer,
                )
            except AuthenticationError:
                if not self._api_keys:
                    raise

        if self._api_keys:
            candidate_hash = hash_api_key(token, pepper=self._pepper)
            matched: APIKeyRecord | None = None
            for record in self._api_keys:
                if hmac.compare_digest(candidate_hash, record.key_hash):
                    matched = record
            if matched is not None:
                return AuthPrincipal(
                    subject=matched.key_id,
                    tenant_id=matched.tenant_id,
                    role=matched.role,
                    auth_method="api_key",
                )

        raise AuthenticationError("Invalid or unrecognized authentication token.")


def resolve_effective_tenant(
    principal: AuthPrincipal,
    requested_tenant_id: str | None = None,
) -> str | None:
    """Derive authoritative tenant_id from token; permit explicit override for admin only."""
    if principal.role == "admin":
        return requested_tenant_id if requested_tenant_id is not None else principal.tenant_id

    if requested_tenant_id is not None and requested_tenant_id != principal.tenant_id:
        raise AuthorizationError("Cross-tenant override is forbidden for non-admin credentials.")

    return principal.tenant_id
