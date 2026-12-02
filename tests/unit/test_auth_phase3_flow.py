import asyncio
import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlencode, urlparse
from uuid import uuid4

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.auth.config import OidcProviderConfig
from app.auth.dependencies import get_authenticated_principal
from app.auth.errors import (
    AuthorizationStateInvalid,
    InvalidIdentityToken,
    SessionExpired,
)
from app.auth.flow import AuthorizationRequest, OidcAuthorizationFlow
from app.auth.models import ActorType, AuthenticatedPrincipal
from app.auth.oidc import OidcClaims, OidcTokenSet
from app.auth.routes import create_auth_router
from app.auth.sessions import SessionRecord

NOW = datetime(2026, 10, 16, 10, 0, tzinfo=UTC)


class MemoryRequestStore:
    def __init__(self) -> None:
        self.items: dict[str, AuthorizationRequest] = {}

    async def put(self, request: AuthorizationRequest) -> None:
        self.items[request.state_digest] = request

    async def consume(self, state_digest: str) -> AuthorizationRequest | None:
        return self.items.pop(state_digest, None)


class MemorySessionStore:
    def __init__(self) -> None:
        self.items: dict[str, SessionRecord] = {}

    async def create(self, session: SessionRecord) -> None:
        self.items[session.token_digest] = session

    async def get_by_token_digest(self, token_digest: str) -> SessionRecord | None:
        return self.items.get(token_digest)

    async def revoke(self, session_id, *, revoked_at: datetime) -> None:
        for digest, session in self.items.items():
            if session.id == session_id:
                self.items[digest] = replace(session, revoked_at=revoked_at)
                return


class IdentityResolver:
    async def resolve(self, claims: OidcClaims) -> AuthenticatedPrincipal:
        return AuthenticatedPrincipal(
            subject=claims.subject,
            issuer=claims.issuer,
            actor_type=ActorType.USER,
            user_id=uuid4(),
            display_name=claims.display_name,
        )


class InvitedResolver(IdentityResolver):
    def __init__(self) -> None:
        self.redeemed: list[tuple[str, str]] = []

    async def redeem_invitation(self, claims: OidcClaims, token: str) -> None:
        self.redeemed.append((claims.subject, token))


class FakeOidcClient:
    def __init__(self) -> None:
        self.claims = OidcClaims(
            issuer="https://identity.example.com",
            subject="subject-123",
            audience=("orvion-client",),
            expires_at=NOW + timedelta(hours=1),
            nonce=None,
            display_name="Demo Engineer",
        )
        self.expected_nonce = ""
        self.signature_validation_called = False

    def authorization_url(self, *, state: str, nonce: str, code_challenge: str) -> str:
        self.expected_nonce = nonce
        return "https://identity.example.com/authorize?" + urlencode(
            {"state": state, "nonce": nonce, "code_challenge": code_challenge}
        )

    async def exchange_code(self, *, code: str, code_verifier: str) -> OidcTokenSet:
        assert code == "authorization-code"
        assert code_verifier
        return OidcTokenSet(
            access_token="provider-access-token",
            id_token="signed-provider-id-token",
            expires_at=NOW + timedelta(hours=1),
        )

    async def validate_id_token(self, *, token: str, expected_nonce: str) -> OidcClaims:
        assert token == "signed-provider-id-token"
        self.signature_validation_called = True
        claims = self.claims
        if claims.nonce is None:
            claims = replace(claims, nonce=expected_nonce)
        return claims


def build_flow():
    client = FakeOidcClient()
    requests = MemoryRequestStore()
    sessions = MemorySessionStore()
    flow = OidcAuthorizationFlow(
        config=OidcProviderConfig(
            enabled=True,
            issuer_url="https://identity.example.com",
            client_id="orvion-client",
            client_secret="server-side-secret",
            redirect_uri="https://orvion.example.com/auth/callback",
        ),
        client=client,
        requests=requests,
        sessions=sessions,
        identities=IdentityResolver(),
        now=lambda: NOW,
    )
    return flow, client, requests, sessions


async def begin(flow: OidcAuthorizationFlow) -> str:
    login = await flow.begin_login()
    return parse_qs(urlparse(login.authorization_url).query)["state"][0]


def test_callback_validates_provider_token_and_stores_only_session_digest() -> None:
    async def scenario() -> None:
        flow, client, _, sessions = build_flow()
        state = await begin(flow)
        result = await flow.complete_callback(code="authorization-code", state=state)

        assert client.signature_validation_called
        assert result.session.token_digest != result.session_token
        assert result.session.token_digest in sessions.items
        assert "provider-access-token" not in repr(result.session)
        assert await flow.session_me(result.session_token) == result.session

    asyncio.run(scenario())


def test_invitation_redemption_follows_verified_oidc_claims() -> None:
    async def scenario() -> None:
        flow, client, _, _ = build_flow()
        invited = InvitedResolver()
        flow._identities = invited
        state = await begin(flow)
        await flow.complete_callback(
            code="authorization-code", state=state, invitation_token="single-use-token"
        )
        assert client.signature_validation_called
        assert invited.redeemed == [("subject-123", "single-use-token")]

    asyncio.run(scenario())


def test_invitation_start_accepts_configured_frontend_origin_only() -> None:
    flow, _, _, _ = build_flow()
    app = FastAPI()
    app.include_router(
        create_auth_router(
            flow, post_login_redirect="http://localhost:5175/devops/dashboard"
        )
    )
    client = TestClient(app)
    payload = {"token": "x" * 48}
    allowed = client.post(
        "/auth/invitations/start",
        json=payload,
        headers={"Origin": "http://localhost:5175"},
    )
    assert allowed.status_code == 204
    assert "httponly" in allowed.headers["set-cookie"].lower()
    denied = client.post(
        "/auth/invitations/start",
        json=payload,
        headers={"Origin": "https://other.example"},
    )
    assert denied.status_code == 403


def test_authorization_state_is_single_use() -> None:
    async def scenario() -> None:
        flow, _, _, _ = build_flow()
        state = await begin(flow)
        await flow.complete_callback(code="authorization-code", state=state)
        with pytest.raises(AuthorizationStateInvalid, match="reused"):
            await flow.complete_callback(code="authorization-code", state=state)

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("claims_change", "message"),
    [
        ({"issuer": "https://attacker.example.com"}, "issuer"),
        ({"audience": ("wrong-client",)}, "audience"),
        ({"nonce": "wrong-nonce"}, "nonce"),
        ({"expires_at": NOW - timedelta(seconds=1)}, "expired"),
    ],
)
def test_callback_rejects_invalid_identity_claims(claims_change, message) -> None:
    async def scenario() -> None:
        flow, client, _, _ = build_flow()
        state = await begin(flow)
        client.claims = replace(client.claims, **claims_change)
        with pytest.raises(InvalidIdentityToken, match=message):
            await flow.complete_callback(code="authorization-code", state=state)

    asyncio.run(scenario())


def test_logout_requires_csrf_and_revokes_session() -> None:
    async def scenario() -> None:
        flow, _, _, _ = build_flow()
        state = await begin(flow)
        result = await flow.complete_callback(code="authorization-code", state=state)
        with pytest.raises(InvalidIdentityToken, match="CSRF"):
            await flow.logout(
                session_token=result.session_token,
                csrf_token="incorrect",
            )
        await flow.logout(
            session_token=result.session_token,
            csrf_token=result.csrf_token,
        )
        with pytest.raises(SessionExpired):
            await flow.session_me(result.session_token)

    asyncio.run(scenario())


def test_callback_is_bound_to_login_browser_and_sets_secure_cookies(caplog) -> None:
    caplog.set_level(logging.INFO, logger="codeassura.identity")
    flow, _, _, _ = build_flow()
    application = FastAPI()
    application.include_router(create_auth_router(flow))
    with TestClient(application, base_url="https://testserver") as initiating_browser:
        login = initiating_browser.get("/auth/login", follow_redirects=False)
        assert login.status_code == 302
        state = parse_qs(urlparse(login.headers["location"]).query)["state"][0]
        with TestClient(
            application, base_url="https://testserver"
        ) as different_browser:
            rejected = different_browser.get(
                "/auth/callback",
                params={"code": "authorization-code", "state": state},
                follow_redirects=False,
            )
        assert rejected.status_code == 401
        assert any(
            record.reason_code == "OIDC_STATE_MISMATCH"
            for record in caplog.records
            if hasattr(record, "reason_code")
        )
        accepted = initiating_browser.get(
            "/auth/callback",
            params={"code": "authorization-code", "state": state},
            follow_redirects=False,
        )
        assert accepted.status_code == 303
        assert any(
            getattr(record, "event_name", None) == "auth.session.created"
            for record in caplog.records
        )
        cookies = accepted.headers.get_list("set-cookie")
        session_cookie = next(
            value for value in cookies if "__Host-orvion_session=" in value
        )
        assert "HttpOnly" in session_cookie
        assert "Secure" in session_cookie
        assert "SameSite=lax" in session_cookie


def test_session_contract_returns_backend_derived_permissions() -> None:
    flow, _, _, _ = build_flow()
    state = asyncio.run(begin(flow))
    callback = asyncio.run(
        flow.complete_callback(code="authorization-code", state=state)
    )
    application = FastAPI()
    application.include_router(create_auth_router(flow))
    with TestClient(application, base_url="https://testserver") as client:
        response = client.get(
            "/auth/session/me",
            headers={"Cookie": f"__Host-orvion_session={callback.session_token}"},
        )

    assert response.status_code == 200
    assert response.json()["permissions"] == []
    assert response.json()["organization"] is None


def test_authenticated_write_requires_session_bound_csrf_token() -> None:
    flow, _, _, sessions = build_flow()
    state = asyncio.run(begin(flow))
    callback = asyncio.run(
        flow.complete_callback(code="authorization-code", state=state)
    )
    sessions.items[callback.session.token_digest] = replace(
        callback.session, expires_at=datetime.now(UTC) + timedelta(minutes=5)
    )
    application = FastAPI()
    application.state.auth_sessions = sessions
    application.state.auth_cookie_name = "orvion_session"

    @application.post("/protected")
    async def protected(principal=Depends(get_authenticated_principal)):
        return {"subject": principal.subject}

    with TestClient(application) as client:
        client.cookies.set("orvion_session", callback.session_token)
        rejected = client.post("/protected")
        accepted = client.post(
            "/protected", headers={"X-CSRF-Token": callback.csrf_token}
        )

    assert rejected.status_code == 403
    assert accepted.status_code == 200
    assert accepted.json() == {"subject": "subject-123"}
