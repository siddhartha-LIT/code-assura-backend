import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from app.auth.config import OidcProviderConfig
from app.auth.errors import InvalidIdentityToken
from app.auth.oidc import (
    HttpOidcClient,
    OidcClaims,
    OidcDiscovery,
    OidcTokenSet,
)
from scripts import capture_oidc_subject
from scripts.capture_oidc_subject import (
    EXPECTED_REDIRECT_URI,
    BootstrapError,
    _parse_callback_target,
    build_config,
    capture_claims,
)


class FakeOidcClient:
    def __init__(self) -> None:
        self.discovered = False
        self.authorization: dict[str, str] = {}
        self.exchange: tuple[str, str] | None = None
        self.validation: tuple[str, str] | None = None

    async def discover(self) -> object:
        self.discovered = True
        return object()

    def authorization_url(
        self, *, state: str, nonce: str, code_challenge: str
    ) -> str:
        self.authorization = {
            "state": state,
            "nonce": nonce,
            "code_challenge": code_challenge,
        }
        return "https://login.example.test/authorize"

    async def exchange_code(
        self, *, code: str, code_verifier: str
    ) -> OidcTokenSet:
        self.exchange = (code, code_verifier)
        return OidcTokenSet(
            access_token="not-printed",
            id_token="signed-id-token",
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
        )

    async def validate_id_token(
        self, *, token: str, expected_nonce: str
    ) -> OidcClaims:
        self.validation = (token, expected_nonce)
        return OidcClaims(
            issuer="https://login.example.test/tenant/v2.0",
            subject="verified-subject",
            audience=("client",),
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
            nonce=expected_nonce,
        )


def _settings(**overrides):
    values = {
        "auth_enabled": False,
        "oidc_provider_name": "entra-id",
        "oidc_issuer_url": "https://login.example.test/tenant/v2.0",
        "oidc_client_id": "client",
        "oidc_client_secret": "secret",
        "oidc_redirect_uri": EXPECTED_REDIRECT_URI,
        "oidc_audience": None,
        "oidc_scopes": "openid profile email",
        "oidc_allow_insecure_localhost": True,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_config_requires_disabled_auth_and_exact_callback() -> None:
    assert build_config(_settings()).redirect_uri == EXPECTED_REDIRECT_URI
    with pytest.raises(BootstrapError, match="AUTH_ENABLED"):
        build_config(_settings(auth_enabled=True))
    with pytest.raises(BootstrapError, match="OIDC_REDIRECT_URI"):
        build_config(_settings(oidc_redirect_uri="http://localhost:8001/callback"))
    with pytest.raises(BootstrapError, match="Secret ID"):
        build_config(
            _settings(
                oidc_client_secret="11111111-2222-3333-4444-555555555555"
            )
        )


def test_callback_requires_exact_path_state_and_single_code() -> None:
    assert _parse_callback_target(
        "/auth/callback?state=expected&code=one-time-code", "expected"
    ) == "one-time-code"
    with pytest.raises(BootstrapError, match="state"):
        _parse_callback_target(
            "/auth/callback?state=attacker&code=one-time-code", "expected"
        )
    with pytest.raises(BootstrapError, match="path"):
        _parse_callback_target(
            "/wrong?state=expected&code=one-time-code", "expected"
        )


def test_capture_uses_discovery_state_nonce_and_pkce() -> None:
    async def scenario() -> None:
        client = FakeOidcClient()
        opened: list[str] = []

        async def callback(state: str) -> str:
            assert state == client.authorization["state"]
            return "one-time-code"

        claims = await capture_claims(
            client,
            receive_callback=callback,
            open_browser=lambda url: opened.append(url) is None,
        )

        assert client.discovered
        assert opened == ["https://login.example.test/authorize"]
        assert client.authorization["code_challenge"]
        assert client.exchange is not None and client.exchange[0] == "one-time-code"
        assert client.exchange[1]
        assert client.validation == (
            "signed-id-token",
            client.authorization["nonce"],
        )
        assert claims.subject == "verified-subject"

    asyncio.run(scenario())


def test_authorization_url_does_not_leak_through_callback_parser() -> None:
    target = "/auth/callback?state=expected&code=secret-code"
    assert parse_qs(urlparse(target).query)["code"] == ["secret-code"]
    with pytest.raises(BootstrapError) as error:
        _parse_callback_target(target.replace("expected", "wrong"), "expected")
    assert "secret-code" not in str(error.value)


def test_port_conflict_fails_without_stopping_service(monkeypatch) -> None:
    def occupied_port(*args, **kwargs):
        raise OSError("address already in use")

    monkeypatch.setattr(capture_oidc_subject, "HTTPServer", occupied_port)
    with pytest.raises(BootstrapError, match="no existing service was stopped"):
        capture_oidc_subject._receive_callback("expected-state")


def test_token_exchange_surfaces_only_safe_oauth_error_code() -> None:
    async def scenario() -> None:
        async def respond(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                401,
                json={
                    "error": "invalid_client",
                    "error_description": "sensitive provider diagnostics",
                },
            )

        config = OidcProviderConfig(
            enabled=True,
            issuer_url="https://login.example.test/tenant/v2.0",
            client_id="client",
            client_secret="secret-value",
            redirect_uri=EXPECTED_REDIRECT_URI,
            allow_insecure_localhost=True,
        )
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            client = HttpOidcClient(config=config, client=http)
            client._discovery = OidcDiscovery(
                issuer=config.issuer_url or "",
                authorization_endpoint="https://login.example.test/authorize",
                token_endpoint="https://login.example.test/token",
                jwks_uri="https://login.example.test/keys",
                token_endpoint_auth_methods=("client_secret_post",),
            )
            with pytest.raises(InvalidIdentityToken) as error:
                await client.exchange_code(
                    code="one-time-code", code_verifier="pkce-verifier"
                )
        message = str(error.value)
        assert "invalid_client" in message
        assert "sensitive provider diagnostics" not in message
        assert "one-time-code" not in message
        assert "pkce-verifier" not in message

    asyncio.run(scenario())
