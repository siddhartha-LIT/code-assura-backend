"""Tenant-scoped, verified-identity invitation lifecycle."""

import hashlib
import re
import secrets
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.errors import AccessDenied, AuthError
from app.auth.models import ActorType, AuthenticatedPrincipal
from app.auth.oidc import OidcClaims
from app.auth.permissions import Permission, Role, has_permission
from app.core.config import settings
from app.core.observability import CORRELATION_ID
from app.models.identity import (
    AuditEventModel,
    OrganizationInvitationModel,
    OrganizationMembershipModel,
    OrganizationModel,
    UserModel,
)


class InvitationConflict(AuthError):
    pass


class InvitationGone(AuthError):
    pass


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _audit(
    session: Session,
    organization_id: UUID,
    action: str,
    resource_id: UUID,
    *,
    actor_membership_id: UUID | None = None,
    actor_user_id: UUID | None = None,
) -> None:
    session.add(
        AuditEventModel(
            organization_id=organization_id,
            actor_type="user" if actor_user_id else "system",
            actor_membership_id=actor_membership_id,
            actor_user_id=actor_user_id,
            action=action,
            resource_type="organization_invitation",
            resource_id=str(resource_id),
            decision="allowed",
            sanitized_metadata={},
            correlation_id=CORRELATION_ID.get() or None,
        )
    )


class InvitationService:
    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self._session_factory = session_factory

    @staticmethod
    def _platform_authority(
        session: Session, principal: AuthenticatedPrincipal
    ) -> OrganizationMembershipModel:
        if principal.actor_type is not ActorType.USER or principal.user_id is None:
            raise AccessDenied("Platform organization authority required")
        authority = session.scalar(
            select(OrganizationMembershipModel).where(
                OrganizationMembershipModel.user_id == principal.user_id,
                OrganizationMembershipModel.organization_id
                == principal.organization_id,
                OrganizationMembershipModel.role == Role.PLATFORM_ADMIN.value,
                OrganizationMembershipModel.status == "active",
            )
        )
        if authority is None:
            raise AccessDenied("Platform organization authority required")
        return authority

    def list_organizations(
        self, principal: AuthenticatedPrincipal, offset: int, limit: int
    ):
        with self._session_factory() as session:
            self._platform_authority(session, principal)
            total = (
                session.scalar(select(func.count()).select_from(OrganizationModel)) or 0
            )
            rows = session.scalars(
                select(OrganizationModel)
                .order_by(
                    OrganizationModel.created_at.desc(), OrganizationModel.id.desc()
                )
                .offset(offset)
                .limit(limit)
            ).all()
            return rows, total

    def provision_organization(
        self,
        principal: AuthenticatedPrincipal,
        *,
        slug: str,
        display_name: str,
        owner_email: str,
        owner_issuer: str,
        owner_subject: str,
    ) -> tuple[OrganizationModel, OrganizationInvitationModel, str]:
        """Create a tenant and first-owner invitation in one transaction."""
        slug = slug.strip().lower()
        owner_issuer = owner_issuer.rstrip("/").strip()
        owner_subject = owner_subject.strip()
        owner_email = owner_email.strip().casefold()
        if not re.fullmatch(r"[a-z][a-z0-9-]{2,62}", slug):
            raise ValueError(
                "Organization identifier must be 3-63 lowercase characters"
            )
        if not display_name.strip() or not owner_email or not owner_subject:
            raise ValueError("Organization and verified owner binding are required")
        if owner_issuer != (settings.oidc_issuer_url or "").rstrip("/"):
            raise ValueError("Owner issuer must match the configured identity provider")
        token = secrets.token_urlsafe(48)
        now = datetime.now(UTC)
        try:
            with self._session_factory() as session:
                authority = self._platform_authority(session, principal)
                if (
                    session.scalar(
                        select(OrganizationModel.id).where(
                            func.lower(OrganizationModel.slug) == slug
                        )
                    )
                    is not None
                ):
                    raise InvitationConflict("Organization identifier already exists")
                organization = OrganizationModel(
                    slug=slug, display_name=display_name.strip(), status="active"
                )
                session.add(organization)
                session.flush()
                invitation = OrganizationInvitationModel(
                    organization_id=organization.id,
                    normalized_email=owner_email,
                    bound_issuer=owner_issuer,
                    bound_subject=owner_subject,
                    role=Role.ORGANIZATION_OWNER.value,
                    status="pending",
                    token_digest=_digest(token),
                    invited_by_membership_id=None,
                    created_at=now,
                    expires_at=now
                    + timedelta(hours=settings.identity_invitation_expiry_hours),
                )
                session.add(invitation)
                session.flush()
                _audit(
                    session,
                    principal.organization_id,
                    "identity.organization.provisioned",
                    organization.id,
                    actor_membership_id=authority.id,
                    actor_user_id=principal.user_id,
                )
                _audit(
                    session,
                    organization.id,
                    "identity.invitation.created",
                    invitation.id,
                )
                session.commit()
                session.refresh(organization)
                session.refresh(invitation)
                return organization, invitation, token
        except IntegrityError as error:
            raise InvitationConflict(
                "Organization or owner invitation conflicts"
            ) from error

    @staticmethod
    def _manager(
        session: Session, principal: AuthenticatedPrincipal, organization_id: UUID
    ) -> OrganizationMembershipModel:
        if (
            principal.actor_type is not ActorType.USER
            or principal.user_id is None
            or not has_permission(
                principal, Permission.MEMBERSHIP_MANAGE, organization_id=organization_id
            )
        ):
            raise AccessDenied("Membership management permission required")
        membership = session.scalar(
            select(OrganizationMembershipModel).where(
                OrganizationMembershipModel.user_id == principal.user_id,
                OrganizationMembershipModel.organization_id == organization_id,
                OrganizationMembershipModel.status == "active",
            )
        )
        if membership is None:
            raise AccessDenied("Active membership required")
        return membership

    def list(
        self,
        principal: AuthenticatedPrincipal,
        organization_id: UUID,
        offset: int,
        limit: int,
        status: str | None = None,
        search: str | None = None,
    ):
        with self._session_factory() as session:
            self._manager(session, principal, organization_id)
            conditions = [
                OrganizationInvitationModel.organization_id == organization_id
            ]
            if status:
                conditions.append(OrganizationInvitationModel.status == status)
            if search:
                conditions.append(
                    OrganizationInvitationModel.normalized_email.ilike(
                        f"%{search.strip()}%"
                    )
                )
            total = (
                session.scalar(
                    select(func.count())
                    .select_from(OrganizationInvitationModel)
                    .where(*conditions)
                )
                or 0
            )
            rows = session.scalars(
                select(OrganizationInvitationModel)
                .where(*conditions)
                .order_by(
                    OrganizationInvitationModel.created_at.desc(),
                    OrganizationInvitationModel.id.desc(),
                )
                .offset(offset)
                .limit(limit)
            ).all()
            return rows, total

    def create(
        self,
        principal: AuthenticatedPrincipal,
        organization_id: UUID,
        *,
        email: str,
        issuer: str,
        subject: str,
        role: Role,
    ) -> tuple[OrganizationInvitationModel, str]:
        if role is Role.PLATFORM_ADMIN:
            raise AccessDenied("Platform authority cannot be invited into a tenant")
        normalized_email = email.strip().casefold()
        issuer = issuer.rstrip("/").strip()
        subject = subject.strip()
        if not normalized_email or not issuer or not subject:
            raise ValueError("Verified identity binding and delivery address required")
        token = secrets.token_urlsafe(48)
        now = datetime.now(UTC)
        try:
            with self._session_factory() as session:
                manager = self._manager(session, principal, organization_id)
                organization = session.scalar(
                    select(OrganizationModel).where(
                        OrganizationModel.id == organization_id,
                        OrganizationModel.status == "active",
                    )
                )
                if organization is None:
                    raise AccessDenied("Organization is unavailable")
                session.execute(
                    update(OrganizationInvitationModel)
                    .where(
                        OrganizationInvitationModel.organization_id == organization_id,
                        OrganizationInvitationModel.bound_issuer == issuer,
                        OrganizationInvitationModel.bound_subject == subject,
                        OrganizationInvitationModel.status == "pending",
                        OrganizationInvitationModel.expires_at <= now,
                    )
                    .values(status="expired")
                )
                if session.scalar(
                    select(OrganizationMembershipModel.id)
                    .join(
                        UserModel, UserModel.id == OrganizationMembershipModel.user_id
                    )
                    .where(
                        OrganizationMembershipModel.organization_id == organization_id,
                        OrganizationMembershipModel.status == "active",
                        UserModel.oidc_issuer == issuer,
                        UserModel.oidc_subject == subject,
                    )
                ):
                    raise InvitationConflict("Identity is already a member")
                row = OrganizationInvitationModel(
                    organization_id=organization_id,
                    normalized_email=normalized_email,
                    bound_issuer=issuer,
                    bound_subject=subject,
                    role=role.value,
                    status="pending",
                    token_digest=_digest(token),
                    invited_by_membership_id=manager.id,
                    created_at=now,
                    expires_at=now
                    + timedelta(hours=settings.identity_invitation_expiry_hours),
                )
                session.add(row)
                session.flush()
                _audit(
                    session,
                    organization_id,
                    "identity.invitation.created",
                    row.id,
                    actor_membership_id=manager.id,
                    actor_user_id=principal.user_id,
                )
                session.commit()
                session.refresh(row)
                return row, token
        except IntegrityError as error:
            raise InvitationConflict(
                "An invitation already exists for this identity"
            ) from error

    def revoke(
        self,
        principal: AuthenticatedPrincipal,
        organization_id: UUID,
        invitation_id: UUID,
    ) -> None:
        with self._session_factory() as session:
            manager = self._manager(session, principal, organization_id)
            row = session.scalar(
                select(OrganizationInvitationModel)
                .where(
                    OrganizationInvitationModel.id == invitation_id,
                    OrganizationInvitationModel.organization_id == organization_id,
                )
                .with_for_update()
            )
            if row is None:
                raise InvitationGone("Invitation not found")
            if row.status != "pending":
                raise InvitationGone("Invitation is no longer pending")
            row.status = "revoked"
            row.revoked_at = datetime.now(UTC)
            _audit(
                session,
                organization_id,
                "identity.invitation.revoked",
                row.id,
                actor_membership_id=manager.id,
                actor_user_id=principal.user_id,
            )
            session.commit()

    def resend(
        self,
        principal: AuthenticatedPrincipal,
        organization_id: UUID,
        invitation_id: UUID,
    ) -> tuple[OrganizationInvitationModel, str]:
        token = secrets.token_urlsafe(48)
        now = datetime.now(UTC)
        with self._session_factory() as session:
            manager = self._manager(session, principal, organization_id)
            row = session.scalar(
                select(OrganizationInvitationModel)
                .where(
                    OrganizationInvitationModel.id == invitation_id,
                    OrganizationInvitationModel.organization_id == organization_id,
                )
                .with_for_update()
            )
            if row is None or row.status != "pending" or _utc(row.expires_at) <= now:
                raise InvitationGone("Invitation is no longer pending")
            row.token_digest = _digest(token)
            row.expires_at = now + timedelta(
                hours=settings.identity_invitation_expiry_hours
            )
            _audit(
                session,
                organization_id,
                "identity.invitation.resent",
                row.id,
                actor_membership_id=manager.id,
                actor_user_id=principal.user_id,
            )
            session.commit()
            session.refresh(row)
            return row, token

    def redeem(self, claims: OidcClaims, token: str) -> None:
        """Atomically bind a new verified OIDC subject to one membership."""
        if not token or len(token) > 256:
            raise InvitationGone("Invitation unavailable")
        now = datetime.now(UTC)
        try:
            with self._session_factory() as session:
                row = session.scalar(
                    select(OrganizationInvitationModel)
                    .where(OrganizationInvitationModel.token_digest == _digest(token))
                    .with_for_update()
                )
                if (
                    row is None
                    or row.status != "pending"
                    or _utc(row.expires_at) <= now
                ):
                    raise InvitationGone("Invitation unavailable")
                if (
                    row.bound_issuer != claims.issuer.rstrip("/")
                    or row.bound_subject != claims.subject
                ):
                    raise AccessDenied("Invitation identity mismatch")
                organization = session.scalar(
                    select(OrganizationModel).where(
                        OrganizationModel.id == row.organization_id,
                        OrganizationModel.status == "active",
                    )
                )
                if organization is None:
                    raise InvitationGone("Organization unavailable")
                user = session.scalar(
                    select(UserModel).where(
                        UserModel.oidc_issuer == row.bound_issuer,
                        UserModel.oidc_subject == row.bound_subject,
                        UserModel.status == "active",
                    )
                )
                if user is None:
                    user = UserModel(
                        oidc_issuer=row.bound_issuer,
                        oidc_subject=row.bound_subject,
                        normalized_email=row.normalized_email,
                        display_name=claims.display_name,
                        status="active",
                    )
                    session.add(user)
                    session.flush()
                if session.scalar(
                    select(OrganizationMembershipModel.id).where(
                        OrganizationMembershipModel.organization_id
                        == row.organization_id,
                        OrganizationMembershipModel.user_id == user.id,
                    )
                ):
                    raise InvitationConflict("Membership already exists")
                membership = OrganizationMembershipModel(
                    organization_id=row.organization_id,
                    user_id=user.id,
                    role=row.role,
                    status="active",
                    invited_at=row.created_at,
                )
                session.add(membership)
                session.flush()
                row.status = "accepted"
                row.accepted_at = now
                row.accepted_user_id = user.id
                _audit(
                    session,
                    row.organization_id,
                    "identity.invitation.accepted",
                    row.id,
                    actor_membership_id=membership.id,
                    actor_user_id=user.id,
                )
                session.commit()
        except IntegrityError as error:
            raise InvitationConflict(
                "Invitation or membership was already consumed"
            ) from error
