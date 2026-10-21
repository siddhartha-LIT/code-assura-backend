"""Capture a signature-validated OIDC issuer and subject without persistence."""

from __future__ import annotations

import asyncio
import hmac
import re
import secrets
import sys
import webbrowser
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Protocol
from urllib.parse import parse_qs, urlparse

import httpx

from app.auth.config import OidcProviderConfig
from app.auth.oidc import HttpOidcClient, OidcClaims, create_pkce_pair
from app.core.config import Settings

EXPECTED_REDIRECT_URI = "http://localhost:8000/auth/callback"
CALLBACK_TIMEOUT_SECONDS = 300


class BootstrapError(RuntimeError):
    """Safe operator-facing bootstrap failure."""


class BootstrapOidcClient(Protocol):
    async def discover(self) -> object: ...

    def authorization_url(
        self, *, state: str, nonce: str, code_challenge: str
    ) -> str: ...

    async def exchange_code(self, *, code: str, code_verifier: str): ...

    async def validate_id_token(
        self, *, token: str, expected_nonce: str
    ) -> OidcClaims: ...


def build_config(settings: Settings) -> OidcProviderConfig:
    if settings.auth_enabled:
        raise BootstrapError("AUTH_ENABLED must remain false during bootstrap")
    if settings.oidc_redirect_uri != EXPECTED_REDIRECT_URI:
        raise BootstrapError(
            f"OIDC_REDIRECT_URI must be {EXPECTED_REDIRECT_URI}"
        )
    if re.fullmatch(
        r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}",
        settings.oidc_client_secret or "",
    ):
        raise BootstrapError(
            "OIDC_CLIENT_SECRET appears to be an Entra Secret ID; "
            "configure the secret Value instead"
        )
    config = OidcProviderConfig(
        enabled=True,
        provider_name=settings.oidc_provider_name,
        issuer_url=settings.oidc_issuer_url,
        client_id=settings.oidc_client_id,
        client_secret=settings.oidc_client_secret,
        redirect_uri=settings.oidc_redirect_uri,
        audience=settings.oidc_audience,
        scopes=tuple(settings.oidc_scopes.split()),
        allow_insecure_localhost=settings.oidc_allow_insecure_localhost,
    )
    config.validate()
    return config


def _parse_callback_target(target: str, expected_state: str) -> str:
    if len(target) > 8192:
        raise BootstrapError("OIDC callback request is too large")
    parsed = urlparse(target)
    if parsed.path != "/auth/callback":
        raise BootstrapError("Unexpected callback path")
    values = parse_qs(parsed.query, keep_blank_values=True)
    if "error" in values:
        raise BootstrapError("Microsoft Entra rejected the authorization request")
    states = values.get("state", [])
    codes = values.get("code", [])
    if len(states) != 1 or not hmac.compare_digest(states[0], expected_state):
        raise BootstrapError("OIDC callback state is invalid")
    if len(codes) != 1 or not codes[0]:
        raise BootstrapError("OIDC callback authorization code is missing")
    return codes[0]


def _callback_handler(expected_state: str, result: dict[str, object]):
    class CallbackHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - stdlib handler API
            try:
                result["code"] = _parse_callback_target(self.path, expected_state)
                status = 200
                body = b"Identity verified. You may close this browser tab."
            except BootstrapError as exc:
                result["error"] = exc
                status = 400
                body = b"Identity verification failed. Return to the terminal."
            self.send_response(status)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            # The default logger would expose the authorization code in the URL.
            return

    return CallbackHandler


def _receive_callback(expected_state: str) -> str:
    result: dict[str, object] = {}
    try:
        server = HTTPServer(
            ("127.0.0.1", 8000), _callback_handler(expected_state, result)
        )
    except OSError as exc:
        raise BootstrapError(
            "localhost:8000 is unavailable; no existing service was stopped"
        ) from exc
    server.timeout = CALLBACK_TIMEOUT_SECONDS
    try:
        server.handle_request()
    finally:
        server.server_close()
    if isinstance(result.get("error"), BootstrapError):
        raise result["error"]
    code = result.get("code")
    if not isinstance(code, str):
        raise BootstrapError("Timed out waiting for the OIDC callback")
    return code


async def capture_claims(
    client: BootstrapOidcClient,
    *,
    receive_callback: Callable[[str], Awaitable[str]],
    open_browser: Callable[[str], bool],
) -> OidcClaims:
    await client.discover()
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    pkce = create_pkce_pair()
    authorization_url = client.authorization_url(
        state=state,
        nonce=nonce,
        code_challenge=pkce.challenge,
    )
    if not open_browser(authorization_url):
        raise BootstrapError("Unable to open the system browser")
    code = await receive_callback(state)
    tokens = await client.exchange_code(code=code, code_verifier=pkce.verifier)
    if tokens.expires_at <= datetime.now(UTC):
        raise BootstrapError("OIDC token set has expired")
    return await client.validate_id_token(
        token=tokens.id_token,
        expected_nonce=nonce,
    )


async def _run() -> OidcClaims:
    settings = Settings()
    config = build_config(settings)
    async with httpx.AsyncClient(timeout=15.0) as http_client:
        client = HttpOidcClient(config=config, client=http_client)
        return await capture_claims(
            client,
            receive_callback=lambda state: asyncio.to_thread(
                _receive_callback, state
            ),
            open_browser=webbrowser.open,
        )


def main() -> int:
    try:
        claims = asyncio.run(_run())
    except Exception as exc:  # sanitized boundary: never print provider payloads
        print(f"Bootstrap failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(f"issuer={claims.issuer}")
    print(f"sub={claims.subject}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
