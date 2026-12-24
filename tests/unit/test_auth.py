"""Unit tests for API Bearer authentication (hashed API keys and HS256 JWTs)."""

import base64
import json
import time

import pytest
from pydantic import SecretStr

from enterprise_research_agent.api.auth import (
    APIKeyRecord,
    AuthenticationError,
    AuthorizationError,
    AuthPrincipal,
    AuthService,
    extract_bearer_token,
    hash_api_key,
    issue_jwt,
    parse_api_key_records,
    resolve_effective_tenant,
    verify_jwt,
)
from enterprise_research_agent.config import Settings


def test_api_key_hashing_and_settings_parsing_discards_plaintext() -> None:
    pepper = "test-pepper-value"
    raw_acme = "era_test_acme_key_123"
    prehashed_beta = hash_api_key("era_test_beta_key_456", pepper=pepper)

    config_json = json.dumps(
        [
            {"key_id": "acme-1", "key": raw_acme, "tenant_id": "acme", "role": "user"},
            {"key_id": "beta-1", "key_hash": prehashed_beta, "tenant_id": "beta-corp"},
            {
                "key_id": "admin-1",
                "key_hash": hash_api_key("era_test_admin_key_789", pepper=pepper),
                "tenant_id": None,
                "role": "admin",
            },
        ]
    )
    settings = Settings(
        api_auth_keys=SecretStr(config_json),
        api_key_hash_pepper=SecretStr(pepper),
    )
    service = AuthService.from_settings(settings)
    assert service.has_credentials_configured is True

    acme_principal = service.authenticate_header(f"Bearer {raw_acme}")
    assert acme_principal == AuthPrincipal(
        subject="acme-1",
        tenant_id="acme",
        role="user",
        auth_method="api_key",
    )

    beta_principal = service.authenticate_token("era_test_beta_key_456")
    assert beta_principal.tenant_id == "beta-corp"
    assert beta_principal.role == "user"

    admin_principal = service.authenticate_token("era_test_admin_key_789")
    assert admin_principal.role == "admin"
    assert admin_principal.tenant_id is None

    with pytest.raises(AuthenticationError, match="Invalid or unrecognized"):
        service.authenticate_token("era_test_wrong_key")


def test_parse_api_key_records_rejects_malformed_and_insecure_entries() -> None:
    with pytest.raises(ValueError, match="valid JSON"):
        parse_api_key_records("{not-json")

    with pytest.raises(ValueError, match="JSON array"):
        parse_api_key_records('{"key_id": "a"}')

    with pytest.raises(ValueError, match="exactly one"):
        parse_api_key_records('[{"key_id": "a", "tenant_id": "acme"}]')

    with pytest.raises(ValueError, match="Non-admin API keys must specify"):
        parse_api_key_records(
            json.dumps([{"key_id": "u1", "key_hash": "a" * 64, "tenant_id": None}])
        )

    with pytest.raises(ValueError, match="Duplicate key_id"):
        parse_api_key_records(
            json.dumps(
                [
                    {"key_id": "dup", "key_hash": "a" * 64, "tenant_id": "acme"},
                    {"key_id": "dup", "key_hash": "b" * 64, "tenant_id": "beta-corp"},
                ]
            )
        )

    with pytest.raises(ValueError, match="64-character hexadecimal"):
        APIKeyRecord(key_id="bad", key_hash="not-hex" + "0" * 57, tenant_id="acme")


def test_jwt_issue_and_verify_blocks_tampering_expiry_and_alg_none() -> None:
    secret = "unit-test-hs256-secret-key"
    now = int(time.time())
    token = issue_jwt(
        subject="alice@acme.example",
        tenant_id="acme",
        role="user",
        secret=secret,
        ttl_seconds=300,
        now=now,
    )

    principal = verify_jwt(token, secret=secret, now=now + 10)
    assert principal == AuthPrincipal(
        subject="alice@acme.example",
        tenant_id="acme",
        role="user",
        auth_method="jwt",
    )

    # Expired token rejected
    with pytest.raises(AuthenticationError, match="expired"):
        verify_jwt(token, secret=secret, now=now + 301)

    # Wrong secret rejected
    with pytest.raises(AuthenticationError, match="signature"):
        verify_jwt(token, secret="wrong-secret", now=now + 10)

    # Wrong issuer rejected
    with pytest.raises(AuthenticationError, match="issuer"):
        verify_jwt(token, secret=secret, expected_issuer="other-issuer", now=now + 10)

    # alg=none forgery rejected
    none_header = (
        base64.urlsafe_b64encode(json.dumps({"alg": "none", "typ": "JWT"}).encode())
        .rstrip(b"=")
        .decode()
    )
    payload_part = token.split(".")[1]
    forged = f"{none_header}.{payload_part}."
    with pytest.raises(AuthenticationError, match="HS256 required"):
        verify_jwt(forged, secret=secret, now=now + 10)


def test_extract_bearer_token_and_tenant_resolution_rules() -> None:
    with pytest.raises(AuthenticationError, match="Missing Authorization"):
        extract_bearer_token(None)

    with pytest.raises(AuthenticationError, match="Bearer"):
        extract_bearer_token("Basic dXNlcjpwYXNz")

    assert extract_bearer_token("bearer my-token") == "my-token"

    acme_user = AuthPrincipal(subject="acme-1", tenant_id="acme", role="user")
    assert resolve_effective_tenant(acme_user, None) == "acme"
    assert resolve_effective_tenant(acme_user, "acme") == "acme"

    with pytest.raises(AuthorizationError, match="Cross-tenant override"):
        resolve_effective_tenant(acme_user, "beta-corp")

    admin_user = AuthPrincipal(subject="admin-1", tenant_id=None, role="admin")
    assert resolve_effective_tenant(admin_user, None) is None
    assert resolve_effective_tenant(admin_user, "beta-corp") == "beta-corp"
