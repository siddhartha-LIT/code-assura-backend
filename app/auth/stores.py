"""Durable identity/session adapters and transient authorization requests."""

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.auth.errors import AccessDenied
from app.auth.flow import AuthorizationRequest
from app.auth.models import ActorType, AuthenticatedPrincipal
from app.auth.oidc import OidcClaims
from app.auth.sessions import SessionRecord
from app.models.identity import (
    AuthSessionModel,
    OidcAuthorizationRequestModel,
    OrganizationMembershipModel,
    OrganizationModel,
    UserModel,
)


class InMemoryAuthorizationRequestStore:
    """Single-use, short-lived state storage; provider tokens are never stored."""

    def __init__(self) -> None:
        self._items: dict[str, AuthorizationRequest] = {}
        self._lock = asyncio.Lock()

    async def put(self, request: AuthorizationRequest) -> None:
        async with self._lock:
            now = datetime.now(UTC)
            self._items = {
                key: item for key, item in self._items.items() if item.expires_at > now
            }
            self._items[request.state_digest] = request

    async def consume(self, state_digest: str) -> AuthorizationRequest | None:
        async with self._lock:
            return self._items.pop(state_digest, None)


class SqlAuthorizationRequestStore:
    """PostgreSQL-backed, restart-safe OIDC state with atomic consumption."""

    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self._session_factory = session_factory

    async def put(self, request: AuthorizationRequest) -> None:
        with self._session_factory() as session:
            session.execute(
                delete(OidcAuthorizationRequestModel).where(
                    OidcAuthorizationRequestModel.expires_at <= datetime.now(UTC)
                )
            )
            session.add(
                OidcAuthorizationRequestModel(
                    state_digest=request.state_digest,
                    nonce=request.nonce,
                    code_verifier=request.code_verifier,
                    created_at=request.created_at,
                    expires_at=request.expires_at,
                )
            )
            session.commit()

    async def consume(self, state_digest: str) -> AuthorizationRequest | None:
        with self._session_factory() as session:
            row = session.execute(
                delete(OidcAuthorizationRequestModel)
                .where(OidcAuthorizationRequestModel.state_digest == state_digest)
                .returning(
                    OidcAuthorizationRequestModel.state_digest,
                    OidcAuthorizationRequestModel.nonce,
                    OidcAuthorizationRequestModel.code_verifier,
                    OidcAuthorizationRequestModel.created_at,
                    OidcAuthorizationRequestModel.expires_at,
                )
            ).one_or_none()
            session.commit()
            if row is None:
                return None
            return AuthorizationRequest(
                state_digest=row.state_digest,
                nonce=row.nonce,
                code_verifier=row.code_verifier,
                created_at=row.created_at,
                expires_at=row.expires_at,
            )


class SqlIdentityResolver:
    """Resolve only pre-provisioned active users and tenant memberships."""

    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self._session_factory = session_factory

    async def resolve(self, claims: OidcClaims) -> AuthenticatedPrincipal:
        with self._session_factory() as session:
            user = session.scalar(
                select(UserModel).where(
                    UserModel.oidc_issuer == claims.issuer.rstrip("/"),
                    UserModel.oidc_subject == claims.subject,
                    UserModel.status == "active",
                )
            )
            if user is None:
                raise AccessDenied(
                    "Verified identity has not been provisioned in Orvion AI"
                )
            memberships = session.execute(
                select(OrganizationMembershipModel, OrganizationModel)
                .join(
                    OrganizationModel,
                    OrganizationModel.id == OrganizationMembershipModel.organization_id,
                )
                .where(
                    OrganizationMembershipModel.user_id == user.id,
                    OrganizationMembershipModel.status == "active",
                    OrganizationModel.status == "active",
                )
            ).all()
            if not memberships:
                raise AccessDenied("Verified identity has no active organization")
            if len(memberships) != 1:
                raise AccessDenied(
                    "Workspace selection is required before creating a session"
                )
            membership, organization = memberships[0]
            user.last_login_at = datetime.now(UTC)
            session.commit()
            return AuthenticatedPrincipal(
                subject=user.oidc_subject,
                issuer=user.oidc_issuer,
                actor_type=ActorType.USER,
                user_id=user.id,
                organization_id=organization.id,
                organization_name=organization.display_name,
                email=user.normalized_email,
                display_name=user.display_name,
                roles=frozenset({membership.role}),
            )


class SqlSessionStore:
    """PostgreSQL-backed browser sessions storing only opaque-token digests."""

    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self._session_factory = session_factory

    async def create(self, record: SessionRecord) -> None:
        principal = record.principal
        if principal.user_id is None or principal.organization_id is None:
            raise AccessDenied("A tenant-bound user identity is required")
        with self._session_factory() as session:
            membership = session.scalar(
                select(OrganizationMembershipModel).where(
                    OrganizationMembershipModel.user_id == principal.user_id,
                    OrganizationMembershipModel.organization_id
                    == principal.organization_id,
                    OrganizationMembershipModel.status == "active",
                )
            )
            if membership is None:
                raise AccessDenied("Active organization membership is required")
            session.add(
                AuthSessionModel(
                    id=record.id,
                    session_token_digest=record.token_digest,
                    membership_id=membership.id,
                    user_id=principal.user_id,
                    organization_id=principal.organization_id,
                    csrf_digest=record.csrf_digest,
                    provider_token_envelope_ciphertext=None,
                    client_metadata={},
                    created_at=record.created_at,
                    last_seen_at=record.created_at,
                    expires_at=record.expires_at,
                    revoked_at=record.revoked_at,
                )
            )
            session.commit()

    async def get_by_token_digest(self, token_digest: str) -> SessionRecord | None:
        with self._session_factory() as session:
            result = session.execute(
                select(
                    AuthSessionModel,
                    OrganizationMembershipModel,
                    UserModel,
                    OrganizationModel,
                )
                .join(
                    OrganizationMembershipModel,
                    OrganizationMembershipModel.id == AuthSessionModel.membership_id,
                )
                .join(UserModel, UserModel.id == AuthSessionModel.user_id)
                .join(
                    OrganizationModel,
                    OrganizationModel.id == AuthSessionModel.organization_id,
                )
                .where(
                    AuthSessionModel.session_token_digest == token_digest,
                    OrganizationMembershipModel.status == "active",
                    UserModel.status == "active",
                    OrganizationModel.status == "active",
                )
            ).one_or_none()
            if result is None:
                return None
            row, membership, user, organization = result
            row.last_seen_at = datetime.now(UTC)
            session.commit()
            return SessionRecord(
                id=row.id,
                token_digest=row.session_token_digest,
                principal=AuthenticatedPrincipal(
                    subject=user.oidc_subject,
                    issuer=user.oidc_issuer,
                    actor_type=ActorType.USER,
                    user_id=user.id,
                    organization_id=organization.id,
                    organization_name=organization.display_name,
                    email=user.normalized_email,
                    display_name=user.display_name,
                    roles=frozenset({membership.role}),
                ),
                csrf_digest=row.csrf_digest,
                created_at=row.created_at,
                expires_at=row.expires_at,
                revoked_at=row.revoked_at,
            )

    async def revoke(self, session_id: UUID, *, revoked_at: datetime) -> None:
        with self._session_factory() as session:
            row = session.get(AuthSessionModel, session_id)
            if row is not None and row.revoked_at is None:
                row.revoked_at = revoked_at
                session.commit()
