"""Durable identity/session adapters and transient authorization requests."""

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.auth.errors import AccessDenied
from app.auth.flow import AuthorizationRequest
from app.auth.models import ActorType, AuthenticatedPrincipal
from app.auth.oidc import OidcClaims
from app.auth.sessions import SessionRecord, digest_csrf_token, digest_session_token
from app.core.observability import CORRELATION_ID
from app.models.identity import (
    AuditEventModel,
    AuthSessionModel,
    DemoPasswordCredentialModel,
    OidcAuthorizationRequestModel,
    OrganizationMembershipModel,
    OrganizationModel,
    PendingIdentitySessionModel,
    UserModel,
)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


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

    async def redeem_invitation(self, claims: OidcClaims, token: str) -> None:
        from app.auth.invitations import InvitationService

        InvitationService(self._session_factory).redeem(claims, token)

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

    def __init__(
        self,
        session_factory: Callable[[], Session],
        *,
        idle_timeout: timedelta = timedelta(minutes=30),
        activity_write_interval: timedelta = timedelta(minutes=5),
        demo_sessions_enabled: bool = False,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if (
            idle_timeout <= activity_write_interval
            or activity_write_interval <= timedelta()
        ):
            raise ValueError("Session activity interval must be below idle timeout")
        self._session_factory = session_factory
        self._idle_timeout = idle_timeout
        self._activity_write_interval = activity_write_interval
        self._demo_sessions_enabled = demo_sessions_enabled
        self._now = now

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
                    client_metadata={
                        "idle_tracking_v1": True,
                        "authentication_method": record.authentication_method,
                        **(
                            {"demo_credential_id": str(record.demo_credential_id)}
                            if record.demo_credential_id is not None
                            else {}
                        ),
                    },
                    created_at=record.created_at,
                    last_seen_at=record.created_at,
                    expires_at=record.expires_at,
                    revoked_at=record.revoked_at,
                )
            )
            session.add(
                AuditEventModel(
                    organization_id=principal.organization_id,
                    actor_type="user",
                    actor_membership_id=membership.id,
                    actor_user_id=principal.user_id,
                    action="auth.session.created",
                    resource_type="auth_session",
                    resource_id=str(record.id),
                    decision="allowed",
                    sanitized_metadata={},
                    correlation_id=CORRELATION_ID.get() or None,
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
            now = self._now()
            expires_at = row.expires_at
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=UTC)
            if row.revoked_at is not None or expires_at <= now:
                return None
            authentication_method = row.client_metadata.get(
                "authentication_method", "oidc"
            )
            if authentication_method == "demo":
                if not self._demo_sessions_enabled:
                    return None
                credential_id = row.client_metadata.get("demo_credential_id")
                try:
                    parsed_credential_id = UUID(str(credential_id))
                except (TypeError, ValueError):
                    return None
                credential = session.scalar(
                    select(DemoPasswordCredentialModel).where(
                        DemoPasswordCredentialModel.id == parsed_credential_id,
                        DemoPasswordCredentialModel.organization_id
                        == row.organization_id,
                        DemoPasswordCredentialModel.user_id == row.user_id,
                        DemoPasswordCredentialModel.membership_id
                        == row.membership_id,
                        DemoPasswordCredentialModel.disabled_at.is_(None),
                        DemoPasswordCredentialModel.expires_at > now,
                    )
                )
                if credential is None:
                    return None
            last_seen = row.last_seen_at
            if last_seen.tzinfo is None:
                last_seen = last_seen.replace(tzinfo=UTC)
            if row.client_metadata.get("idle_tracking_v1") is True:
                if last_seen <= now - self._idle_timeout:
                    return None
                if last_seen <= now - self._activity_write_interval:
                    session.execute(
                        update(AuthSessionModel)
                        .where(
                            AuthSessionModel.id == row.id,
                            AuthSessionModel.last_seen_at
                            <= now - self._activity_write_interval,
                            AuthSessionModel.last_seen_at > now - self._idle_timeout,
                            AuthSessionModel.expires_at > now,
                            AuthSessionModel.revoked_at.is_(None),
                        )
                        .values(last_seen_at=now)
                        .execution_options(synchronize_session=False)
                    )
                    session.commit()
                    session.refresh(row)
                    if row.revoked_at is not None:
                        return None
            # A refresh after an activity write catches concurrent revocation.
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
                authentication_method=(
                    "demo" if authentication_method == "demo" else "oidc"
                ),
                demo_credential_id=(
                    parsed_credential_id if authentication_method == "demo" else None
                ),
            )

    async def revoke(self, session_id: UUID, *, revoked_at: datetime) -> None:
        with self._session_factory() as session:
            row = session.get(AuthSessionModel, session_id)
            if row is not None and row.revoked_at is None:
                row.revoked_at = revoked_at
                session.add(
                    AuditEventModel(
                        organization_id=row.organization_id,
                        actor_type="user",
                        actor_membership_id=row.membership_id,
                        actor_user_id=row.user_id,
                        action="auth.session.revoked",
                        resource_type="auth_session",
                        resource_id=str(row.id),
                        decision="allowed",
                        sanitized_metadata={},
                        correlation_id=CORRELATION_ID.get() or None,
                    )
                )
                session.commit()

    async def create_pending(
        self, token: str, claims: OidcClaims, expires_at: datetime
    ) -> None:
        now = self._now()
        with self._session_factory() as session:
            session.execute(
                delete(PendingIdentitySessionModel).where(
                    PendingIdentitySessionModel.expires_at <= now
                )
            )
            session.add(
                PendingIdentitySessionModel(
                    token_digest=digest_session_token(token),
                    issuer=claims.issuer.rstrip("/"),
                    subject=claims.subject,
                    email=claims.email,
                    display_name=claims.display_name,
                    created_at=now,
                    expires_at=expires_at,
                )
            )
            session.commit()

    @staticmethod
    def _workspaces(
        session: Session, issuer: str, subject: str
    ) -> list[dict[str, object]]:
        rows = session.execute(
            select(OrganizationMembershipModel, OrganizationModel)
            .join(UserModel, UserModel.id == OrganizationMembershipModel.user_id)
            .join(
                OrganizationModel,
                OrganizationModel.id == OrganizationMembershipModel.organization_id,
            )
            .where(
                UserModel.oidc_issuer == issuer,
                UserModel.oidc_subject == subject,
                UserModel.status == "active",
                OrganizationMembershipModel.status == "active",
                OrganizationModel.status == "active",
            )
            .order_by(OrganizationModel.display_name, OrganizationModel.id)
        ).all()
        return [
            {
                "id": str(org.id),
                "display_name": org.display_name,
                "slug": org.slug,
                "role": member.role,
            }
            for member, org in rows
        ]

    async def pending_workspaces(self, token: str) -> list[dict[str, object]]:
        with self._session_factory() as session:
            row = session.get(PendingIdentitySessionModel, digest_session_token(token))
            if row is None or _aware(row.expires_at) <= self._now():
                raise AccessDenied("Pending identity expired")
            return self._workspaces(session, row.issuer, row.subject)

    async def user_workspaces(
        self, principal: AuthenticatedPrincipal
    ) -> list[dict[str, object]]:
        with self._session_factory() as session:
            return self._workspaces(session, principal.issuer, principal.subject)

    @staticmethod
    def _principal(
        user: UserModel, membership: OrganizationMembershipModel, org: OrganizationModel
    ) -> AuthenticatedPrincipal:
        return AuthenticatedPrincipal(
            subject=user.oidc_subject,
            issuer=user.oidc_issuer,
            actor_type=ActorType.USER,
            user_id=user.id,
            organization_id=org.id,
            organization_name=org.display_name,
            email=user.normalized_email,
            display_name=user.display_name,
            roles=frozenset({membership.role}),
        )

    @staticmethod
    def _insert_session(
        session: Session, record: SessionRecord, membership: OrganizationMembershipModel
    ) -> None:
        session.add(
            AuthSessionModel(
                id=record.id,
                session_token_digest=record.token_digest,
                membership_id=membership.id,
                user_id=membership.user_id,
                organization_id=membership.organization_id,
                csrf_digest=record.csrf_digest,
                provider_token_envelope_ciphertext=None,
                client_metadata={"idle_tracking_v1": True},
                created_at=record.created_at,
                last_seen_at=record.created_at,
                expires_at=record.expires_at,
            )
        )
        session.add(
            AuditEventModel(
                organization_id=membership.organization_id,
                actor_type="user",
                actor_membership_id=membership.id,
                actor_user_id=membership.user_id,
                action="auth.session.created",
                resource_type="auth_session",
                resource_id=str(record.id),
                decision="allowed",
                sanitized_metadata={},
                correlation_id=CORRELATION_ID.get() or None,
            )
        )

    async def select_pending(
        self,
        token: str,
        organization_id: UUID,
        session_token: str,
        csrf_token: str,
        now: datetime,
        session_ttl: timedelta,
    ) -> SessionRecord:
        from uuid import uuid4

        with self._session_factory() as session:
            row = session.scalar(
                select(PendingIdentitySessionModel)
                .where(
                    PendingIdentitySessionModel.token_digest
                    == digest_session_token(token)
                )
                .with_for_update()
            )
            if row is None or _aware(row.expires_at) <= now:
                raise AccessDenied("Pending identity expired")
            result = session.execute(
                select(UserModel, OrganizationMembershipModel, OrganizationModel)
                .join(
                    OrganizationMembershipModel,
                    OrganizationMembershipModel.user_id == UserModel.id,
                )
                .join(
                    OrganizationModel,
                    OrganizationModel.id == OrganizationMembershipModel.organization_id,
                )
                .where(
                    UserModel.oidc_issuer == row.issuer,
                    UserModel.oidc_subject == row.subject,
                    UserModel.status == "active",
                    OrganizationModel.id == organization_id,
                    OrganizationModel.status == "active",
                    OrganizationMembershipModel.status == "active",
                )
            ).one_or_none()
            if result is None:
                raise AccessDenied("Active membership required")
            user, membership, org = result
            record = SessionRecord(
                id=uuid4(),
                token_digest=digest_session_token(session_token),
                csrf_digest=digest_csrf_token(csrf_token),
                principal=self._principal(user, membership, org),
                created_at=now,
                expires_at=now + session_ttl,
            )
            session.delete(row)
            self._insert_session(session, record, membership)
            user.last_login_at = now
            session.commit()
            return record

    async def switch_organization(
        self,
        current: SessionRecord,
        organization_id: UUID,
        session_token: str,
        csrf_token: str,
        now: datetime,
    ) -> SessionRecord:
        from uuid import uuid4

        with self._session_factory() as session:
            old = session.scalar(
                select(AuthSessionModel)
                .where(AuthSessionModel.id == current.id)
                .with_for_update()
            )
            if (
                old is None
                or old.revoked_at is not None
                or _aware(old.expires_at) <= now
            ):
                raise AccessDenied("Current session unavailable")
            result = session.execute(
                select(UserModel, OrganizationMembershipModel, OrganizationModel)
                .join(
                    OrganizationMembershipModel,
                    OrganizationMembershipModel.user_id == UserModel.id,
                )
                .join(
                    OrganizationModel,
                    OrganizationModel.id == OrganizationMembershipModel.organization_id,
                )
                .where(
                    UserModel.id == old.user_id,
                    UserModel.status == "active",
                    OrganizationModel.id == organization_id,
                    OrganizationModel.status == "active",
                    OrganizationMembershipModel.status == "active",
                )
            ).one_or_none()
            if result is None:
                raise AccessDenied("Target organization membership unavailable")
            user, membership, org = result
            record = SessionRecord(
                id=uuid4(),
                token_digest=digest_session_token(session_token),
                csrf_digest=digest_csrf_token(csrf_token),
                principal=self._principal(user, membership, org),
                created_at=now,
                expires_at=min(_aware(old.expires_at), now + timedelta(hours=8)),
            )
            old.revoked_at = now
            self._insert_session(session, record, membership)
            session.add(
                AuditEventModel(
                    organization_id=old.organization_id,
                    actor_type="user",
                    actor_membership_id=old.membership_id,
                    actor_user_id=old.user_id,
                    action="auth.organization.switched",
                    resource_type="auth_session",
                    resource_id=str(old.id),
                    decision="allowed",
                    sanitized_metadata={},
                    correlation_id=CORRELATION_ID.get() or None,
                )
            )
            session.commit()
            return record
