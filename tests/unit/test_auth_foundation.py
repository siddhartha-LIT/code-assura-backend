from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.auth.config import OidcProviderConfig
from app.auth.errors import AuthConfigurationError, InvalidIdentityToken
from app.auth.models import ActorType, AuthenticatedPrincipal
from app.auth.oidc import create_pkce_pair
from app.auth.permissions import Permission, Role, has_permission
from app.auth.sessions import digest_csrf_token, issue_csrf_token, verify_csrf_token
from app.core.container import ApplicationContainer
from app.main import create_app


def test_disabled_oidc_allows_empty_configuration() -> None:
    OidcProviderConfig().validate()


def test_enabled_oidc_fails_closed_when_configuration_is_missing() -> None:
    with pytest.raises(AuthConfigurationError, match="client_id"):
        OidcProviderConfig(enabled=True).validate()


def test_enabled_oidc_requires_secure_urls() -> None:
    config = OidcProviderConfig(
        enabled=True,
        issuer_url="http://identity.example.com",
        client_id="client",
        client_secret="secret",
        redirect_uri="https://app.example.com/auth/callback",
    )
    with pytest.raises(AuthConfigurationError, match="issuer_url must use HTTPS"):
        config.validate()


def test_pkce_uses_s256_without_padding() -> None:
    pair = create_pkce_pair()
    assert pair.method == "S256"
    assert len(pair.verifier) >= 43
    assert "=" not in pair.challenge


def test_user_principal_requires_internal_identity() -> None:
    with pytest.raises(InvalidIdentityToken, match="internal user_id"):
        AuthenticatedPrincipal(
            subject="provider-subject",
            issuer="https://identity.example.com",
            actor_type=ActorType.USER,
        )


def test_permissions_are_tenant_bound_and_deny_by_default() -> None:
    organization_id = uuid4()
    principal = AuthenticatedPrincipal(
        subject="provider-subject",
        issuer="https://identity.example.com",
        actor_type=ActorType.USER,
        user_id=uuid4(),
        organization_id=organization_id,
        roles=frozenset({Role.DEVELOPER.value}),
    )
    assert has_permission(
        principal, Permission.PROJECT_READ, organization_id=organization_id
    )
    assert not has_permission(
        principal, Permission.PROJECT_WRITE, organization_id=organization_id
    )
    assert not has_permission(
        principal, Permission.PROJECT_READ, organization_id=uuid4()
    )


def test_csrf_tokens_are_verified_from_a_digest() -> None:
    token = issue_csrf_token()
    digest = digest_csrf_token(token)
    assert verify_csrf_token(token, digest)
    assert not verify_csrf_token("different", digest)


def test_auth_status_is_fail_closed_without_provider_configuration() -> None:
    with TestClient(create_app(ApplicationContainer())) as client:
        response = client.get("/auth/status")
    assert response.status_code == 200
    assert response.json() == {
        "enabled": False,
        "provider": None,
        "login_path": None,
        "demo_auth_enabled": False,
    }
