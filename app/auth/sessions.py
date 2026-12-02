"""Server-side browser-session contracts and CSRF utilities."""

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from app.auth.models import AuthenticatedPrincipal


@dataclass(frozen=True, slots=True)
class SessionCookieSettings:
    name: str = "__Host-orvion_session"
    http_only: bool = True
    secure: bool = True
    same_site: Literal["lax", "strict", "none"] = "lax"
    path: str = "/"


@dataclass(frozen=True, slots=True)
class SessionRecord:
    id: UUID
    token_digest: str
    principal: AuthenticatedPrincipal
    csrf_digest: str
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None = None
    authentication_method: Literal["oidc", "demo"] = "oidc"
    demo_credential_id: UUID | None = None


class SessionStore(Protocol):
    async def create(self, session: SessionRecord) -> None: ...

    async def get_by_token_digest(self, token_digest: str) -> SessionRecord | None: ...

    async def revoke(self, session_id: UUID, *, revoked_at: datetime) -> None: ...


def issue_csrf_token() -> str:
    return secrets.token_urlsafe(32)


def issue_session_token() -> str:
    return secrets.token_urlsafe(32)


def digest_session_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def digest_csrf_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def verify_csrf_token(token: str, expected_digest: str) -> bool:
    return hmac.compare_digest(digest_csrf_token(token), expected_digest)
