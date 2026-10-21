import asyncio
import base64
import json
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.hashes import SHA256

from app.auth.config import OidcProviderConfig
from app.auth.errors import InvalidIdentityToken
from app.auth.oidc import HttpOidcClient

NOW = datetime(2026, 10, 17, 8, 0, tzinfo=UTC)
ISSUER = "https://identity.example.com/tenant"


def _encoded(value: object) -> str:
    raw = json.dumps(value, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _integer(value: int) -> str:
    raw = value.to_bytes((value.bit_length() + 7) // 8, "big")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _token(private_key, *, nonce: str, algorithm: str = "RS256") -> str:
    header = _encoded({"alg": algorithm, "kid": "key-1", "typ": "JWT"})
    payload = _encoded(
        {
            "iss": ISSUER,
            "sub": "subject-1",
            "aud": "orvion-client",
            "exp": int((NOW + timedelta(minutes=30)).timestamp()),
            "nbf": int((NOW - timedelta(minutes=1)).timestamp()),
            "nonce": nonce,
            "email": "engineer@example.com",
            "name": "Demo Engineer",
        }
    )
    signed = f"{header}.{payload}".encode()
    signature = private_key.sign(signed, padding.PKCS1v15(), SHA256())
    encoded_signature = base64.urlsafe_b64encode(signature).rstrip(b"=").decode()
    return f"{header}.{payload}.{encoded_signature}"


def _client(private_key):
    public = private_key.public_key().public_numbers()
    calls: list[httpx.Request] = []

    def provider(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path.endswith("/.well-known/openid-configuration"):
            return httpx.Response(
                200,
                json={
                    "issuer": ISSUER,
                    "authorization_endpoint": f"{ISSUER}/authorize",
                    "token_endpoint": f"{ISSUER}/token",
                    "jwks_uri": f"{ISSUER}/keys",
                    "response_types_supported": ["code"],
                    "id_token_signing_alg_values_supported": ["RS256"],
                    "token_endpoint_auth_methods_supported": [
                        "client_secret_basic"
                    ],
                },
            )
        if request.url.path.endswith("/keys"):
            return httpx.Response(
                200,
                json={
                    "keys": [
                        {
                            "kid": "key-1",
                            "kty": "RSA",
                            "use": "sig",
                            "alg": "RS256",
                            "n": _integer(public.n),
                            "e": _integer(public.e),
                        }
                    ]
                },
            )
        if request.url.path.endswith("/token"):
            return httpx.Response(
                200,
                json={
                    "access_token": "server-only-access-token",
                    "id_token": _token(private_key, nonce="nonce-1"),
                    "expires_in": 1800,
                },
            )
        return httpx.Response(404)

    config = OidcProviderConfig(
        enabled=True,
        provider_name="keycloak",
        issuer_url=ISSUER,
        client_id="orvion-client",
        client_secret="provider-secret",
        redirect_uri="https://orvion.example.com/auth/callback",
    )
    http = httpx.AsyncClient(transport=httpx.MockTransport(provider))
    return HttpOidcClient(config, http, now=lambda: NOW), http, calls


def test_discovery_pkce_exchange_and_rs256_validation() -> None:
    async def scenario() -> None:
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        client, http, calls = _client(key)
        try:
            await client.discover()
            authorization_url = client.authorization_url(
                state="state-1", nonce="nonce-1", code_challenge="challenge-1"
            )
            query = parse_qs(urlparse(authorization_url).query)
            assert query["response_type"] == ["code"]
            assert query["code_challenge_method"] == ["S256"]
            tokens = await client.exchange_code(
                code="provider-code", code_verifier="verifier-1"
            )
            claims = await client.validate_id_token(
                token=tokens.id_token, expected_nonce="nonce-1"
            )
            assert claims.subject == "subject-1"
            assert claims.audience == ("orvion-client",)
            token_call = next(
                call for call in calls if call.url.path.endswith("/token")
            )
            assert token_call.headers["authorization"].startswith("Basic ")
            assert b"provider-secret" not in token_call.content
        finally:
            await http.aclose()

    asyncio.run(scenario())


def test_id_token_rejects_unsigned_or_wrongly_signed_content() -> None:
    async def scenario() -> None:
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        attacker = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        client, http, _ = _client(key)
        try:
            await client.discover()
            with pytest.raises(InvalidIdentityToken, match="algorithm"):
                await client.validate_id_token(
                    token=_token(attacker, nonce="nonce-1", algorithm="none"),
                    expected_nonce="nonce-1",
                )
            with pytest.raises(InvalidIdentityToken, match="signature"):
                await client.validate_id_token(
                    token=_token(attacker, nonce="nonce-1"),
                    expected_nonce="nonce-1",
                )
        finally:
            await http.aclose()

    asyncio.run(scenario())
