"""Provider-neutral OIDC authorization-code flow orchestration.

This module is deliberately not wired into the application router. It can be
activated only after the identity migration, durable stores, provider adapter,
and authorization rollout have been approved.
"""

import hashlib
import hmac
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol
from uuid import uuid4

from app.auth.config import OidcProviderConfig
from app.auth.errors import (
    AccessDenied,
    AuthorizationStateInvalid,
    InvalidIdentityToken,
    SessionExpired,
)
from app.auth.models import AuthenticatedPrincipal
from app.auth.oidc import OidcClaims, OidcClient, create_pkce_pair
from app.auth.sessions import (
    SessionRecord,
    SessionStore,
    digest_csrf_token,
    digest_session_token,
    issue_csrf_token,
    issue_session_token,
    verify_csrf_token,
)


@dataclass(frozen=True, slots=True)
class AuthorizationRequest:
    state_digest: str
    nonce: str
    code_verifier: str
    created_at: datetime
    expires_at: datetime


class AuthorizationRequestStore(Protocol):
    async def put(self, request: AuthorizationRequest) -> None: ...

    async def consume(self, state_digest: str) -> AuthorizationRequest | None: ...


class IdentityResolver(Protocol):
    async def resolve(self, claims: OidcClaims) -> AuthenticatedPrincipal: ...


@dataclass(frozen=True, slots=True)
class LoginResult:
    authorization_url: str
    state: str


@dataclass(frozen=True, slots=True)
class CallbackResult:
    session_token: str
    csrf_token: str
    session: SessionRecord


@dataclass(frozen=True, slots=True)
class PendingCallbackResult:
    pending_token: str


class OidcAuthorizationFlow:
    def __init__(
        self,
        *,
        config: OidcProviderConfig,
        client: OidcClient,
        requests: AuthorizationRequestStore,
        sessions: SessionStore,
        identities: IdentityResolver,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        request_ttl: timedelta = timedelta(minutes=10),
        session_ttl: timedelta = timedelta(hours=8),
    ) -> None:
        config.validate()
        if not config.enabled:
            raise ValueError(
                "OIDC authorization flow cannot run while auth is disabled"
            )
        self._config = config
        self._client = client
        self._requests = requests
        self._sessions = sessions
        self._identities = identities
        self._now = now
        self._request_ttl = request_ttl
        self._session_ttl = session_ttl

    async def begin_login(self) -> LoginResult:
        prepare = getattr(self._client, "discover", None)
        if prepare is not None:
            await prepare()
        state = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(32)
        pkce = create_pkce_pair()
        created_at = self._now()
        await self._requests.put(
            AuthorizationRequest(
                state_digest=_digest(state),
                nonce=nonce,
                code_verifier=pkce.verifier,
                created_at=created_at,
                expires_at=created_at + self._request_ttl,
            )
        )
        return LoginResult(
            authorization_url=self._client.authorization_url(
                state=state,
                nonce=nonce,
                code_challenge=pkce.challenge,
            ),
            state=state,
        )

    async def complete_callback(
        self, *, code: str, state: str, invitation_token: str | None = None
    ) -> CallbackResult | PendingCallbackResult:
        if not code or not state:
            raise InvalidIdentityToken("Authorization code and state are required")
        request = await self._requests.consume(_digest(state))
        if request is None or request.expires_at <= self._now():
            raise AuthorizationStateInvalid(
                "Authorization state is invalid, expired, or reused"
            )

        tokens = await self._client.exchange_code(
            code=code,
            code_verifier=request.code_verifier,
        )
        if tokens.expires_at <= self._now():
            raise InvalidIdentityToken("OIDC token set has expired")
        claims = await self._client.validate_id_token(
            token=tokens.id_token,
            expected_nonce=request.nonce,
        )
        self._validate_claims(claims, expected_nonce=request.nonce)
        if invitation_token:
            redeem = getattr(self._identities, "redeem_invitation", None)
            if redeem is None:
                raise InvalidIdentityToken("Invitation redemption is unavailable")
            await redeem(claims, invitation_token)
        try:
            principal = await self._identities.resolve(claims)
        except AccessDenied:
            create_pending = getattr(self._sessions, "create_pending", None)
            if create_pending is None:
                raise
            token = issue_session_token()
            await create_pending(
                token,
                claims,
                min(tokens.expires_at, self._now() + timedelta(minutes=10)),
            )
            return PendingCallbackResult(pending_token=token)

        session_token = issue_session_token()
        csrf_token = issue_csrf_token()
        created_at = self._now()
        session = SessionRecord(
            id=uuid4(),
            token_digest=digest_session_token(session_token),
            principal=principal,
            csrf_digest=digest_csrf_token(csrf_token),
            created_at=created_at,
            expires_at=min(tokens.expires_at, created_at + self._session_ttl),
        )
        await self._sessions.create(session)
        return CallbackResult(
            session_token=session_token,
            csrf_token=csrf_token,
            session=session,
        )

    async def select_organization(
        self, pending_token: str, organization_id: object
    ) -> CallbackResult:
        select_pending = getattr(self._sessions, "select_pending", None)
        if select_pending is None or not pending_token:
            raise AccessDenied("Workspace selection is unavailable")
        session_token = issue_session_token()
        csrf_token = issue_csrf_token()
        session = await select_pending(
            pending_token,
            organization_id,
            session_token,
            csrf_token,
            self._now(),
            self._session_ttl,
        )
        return CallbackResult(
            session_token=session_token, csrf_token=csrf_token, session=session
        )

    async def pending_workspaces(self, pending_token: str) -> list[dict[str, object]]:
        workspaces = getattr(self._sessions, "pending_workspaces", None)
        if workspaces is None or not pending_token:
            raise AccessDenied("Pending identity unavailable")
        return await workspaces(pending_token)

    async def user_workspaces(self, session_token: str) -> list[dict[str, object]]:
        current = await self._get_active_session(session_token)
        workspaces = getattr(self._sessions, "user_workspaces", None)
        if workspaces is None:
            raise AccessDenied("Workspace listing unavailable")
        return await workspaces(current.principal)

    async def switch_organization(
        self, session_token: str, csrf_token: str, organization_id: object
    ) -> CallbackResult:
        current = await self._get_active_session(session_token)
        if not verify_csrf_token(csrf_token, current.csrf_digest):
            raise InvalidIdentityToken("CSRF validation failed")
        switch = getattr(self._sessions, "switch_organization", None)
        if switch is None:
            raise AccessDenied("Organization switching unavailable")
        new_token, new_csrf = issue_session_token(), issue_csrf_token()
        session = await switch(
            current, organization_id, new_token, new_csrf, self._now()
        )
        return CallbackResult(
            session_token=new_token, csrf_token=new_csrf, session=session
        )

    async def session_me(self, session_token: str) -> SessionRecord:
        session = await self._get_active_session(session_token)
        return session

    async def logout(self, *, session_token: str, csrf_token: str) -> None:
        session = await self._get_active_session(session_token)
        if not verify_csrf_token(csrf_token, session.csrf_digest):
            raise InvalidIdentityToken("CSRF validation failed")
        await self._sessions.revoke(session.id, revoked_at=self._now())

    async def _get_active_session(self, session_token: str) -> SessionRecord:
        if not session_token:
            raise SessionExpired("Session cookie is missing")
        session = await self._sessions.get_by_token_digest(
            digest_session_token(session_token)
        )
        if (
            session is None
            or session.revoked_at is not None
            or session.expires_at <= self._now()
        ):
            raise SessionExpired("Session is absent, expired, or revoked")
        return session

    def _validate_claims(self, claims: OidcClaims, *, expected_nonce: str) -> None:
        expected_issuer = (self._config.issuer_url or "").rstrip("/")
        if claims.issuer.rstrip("/") != expected_issuer:
            raise InvalidIdentityToken("Identity token issuer is invalid")
        expected_audience = self._config.audience or self._config.client_id or ""
        if expected_audience not in claims.audience:
            raise InvalidIdentityToken("Identity token audience is invalid")
        if not claims.nonce or not hmac.compare_digest(claims.nonce, expected_nonce):
            raise InvalidIdentityToken("Identity token nonce is invalid")
        if claims.expires_at <= self._now():
            raise InvalidIdentityToken("Identity token has expired")


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()
