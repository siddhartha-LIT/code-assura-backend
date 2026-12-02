"""Verified first-sign-in identity claims requiring tenant administrator approval."""

import secrets
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.errors import AccessDenied, AuthError
from app.auth.invitations import _digest
from app.auth.models import AuthenticatedPrincipal
from app.auth.permissions import Permission, Role, has_permission
from app.core.config import settings
from app.core.observability import CORRELATION_ID
from app.models.identity import (
    AuditEventModel,
    IdentityClaimModel,
    OrganizationInvitationModel,
    OrganizationMembershipModel,
    OrganizationModel,
    PendingIdentitySessionModel,
    UserModel,
)


class ClaimConflict(AuthError):
    pass


class IdentityClaimService:
    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self._session_factory = session_factory

    def request(self, pending_token: str, organization_id: UUID) -> UUID:
        now = datetime.now(UTC)
        try:
            with self._session_factory() as session:
                pending = session.get(
                    PendingIdentitySessionModel, _digest(pending_token)
                )
                if (
                    pending is None
                    or pending.expires_at.replace(
                        tzinfo=pending.expires_at.tzinfo or UTC
                    )
                    <= now
                ):
                    raise AccessDenied("Verified identity session expired")
                org = session.scalar(
                    select(OrganizationModel).where(
                        OrganizationModel.id == organization_id,
                        OrganizationModel.status == "active",
                    )
                )
                if org is None:
                    raise AccessDenied("Organization unavailable")
                if session.scalar(
                    select(OrganizationMembershipModel.id)
                    .join(
                        UserModel, UserModel.id == OrganizationMembershipModel.user_id
                    )
                    .where(
                        OrganizationMembershipModel.organization_id == organization_id,
                        OrganizationMembershipModel.status == "active",
                        UserModel.oidc_issuer == pending.issuer,
                        UserModel.oidc_subject == pending.subject,
                    )
                ):
                    raise ClaimConflict("Identity already has access")
                existing = session.scalar(
                    select(IdentityClaimModel).where(
                        IdentityClaimModel.organization_id == organization_id,
                        IdentityClaimModel.issuer == pending.issuer,
                        IdentityClaimModel.subject == pending.subject,
                        IdentityClaimModel.status == "pending",
                    )
                )
                if existing is not None:
                    return existing.id
                claim = IdentityClaimModel(
                    organization_id=organization_id,
                    issuer=pending.issuer,
                    subject=pending.subject,
                    email=pending.email,
                    display_name=pending.display_name,
                    status="pending",
                    created_at=now,
                )
                session.add(claim)
                session.flush()
                self._audit(
                    session, organization_id, "identity.claim.requested", claim.id
                )
                session.commit()
                return claim.id
        except IntegrityError as error:
            raise ClaimConflict("Identity claim already pending") from error

    @staticmethod
    def _audit(
        session: Session,
        org_id: UUID,
        action: str,
        claim_id: UUID,
        actor: OrganizationMembershipModel | None = None,
    ) -> None:
        session.add(
            AuditEventModel(
                organization_id=org_id,
                actor_type="user" if actor else "system",
                actor_membership_id=actor.id if actor else None,
                actor_user_id=actor.user_id if actor else None,
                action=action,
                resource_type="identity_claim",
                resource_id=str(claim_id),
                decision="allowed",
                sanitized_metadata={},
                correlation_id=CORRELATION_ID.get() or None,
            )
        )

    def list(
        self, principal: AuthenticatedPrincipal, org_id: UUID, offset: int, limit: int
    ) -> tuple[list[IdentityClaimModel], int]:
        if not has_permission(
            principal, Permission.MEMBERSHIP_MANAGE, organization_id=org_id
        ):
            raise AccessDenied("Membership administration required")
        with self._session_factory() as session:
            query = IdentityClaimModel.organization_id == org_id
            total = (
                session.scalar(
                    select(func.count()).select_from(IdentityClaimModel).where(query)
                )
                or 0
            )
            rows = session.scalars(
                select(IdentityClaimModel)
                .where(query)
                .order_by(
                    IdentityClaimModel.created_at.desc(), IdentityClaimModel.id.desc()
                )
                .offset(offset)
                .limit(limit)
            ).all()
            return rows, total

    def decide(
        self,
        principal: AuthenticatedPrincipal,
        org_id: UUID,
        claim_id: UUID,
        approve: bool,
        email: str | None,
        role: Role,
    ) -> tuple[str | None, OrganizationInvitationModel | None]:
        if role is Role.PLATFORM_ADMIN:
            raise AccessDenied("Platform authority cannot be granted here")
        if not has_permission(
            principal, Permission.MEMBERSHIP_MANAGE, organization_id=org_id
        ):
            raise AccessDenied("Membership administration required")
        now = datetime.now(UTC)
        try:
            return self._decide_locked(
                principal, org_id, claim_id, approve, email, role, now
            )
        except IntegrityError as error:
            raise ClaimConflict("Identity invitation already pending") from error

    def _decide_locked(
        self,
        principal: AuthenticatedPrincipal,
        org_id: UUID,
        claim_id: UUID,
        approve: bool,
        email: str | None,
        role: Role,
        now: datetime,
    ) -> tuple[str | None, OrganizationInvitationModel | None]:
        with self._session_factory() as session:
            org = session.scalar(
                select(OrganizationModel)
                .where(
                    OrganizationModel.id == org_id, OrganizationModel.status == "active"
                )
                .with_for_update()
            )
            actor = session.scalar(
                select(OrganizationMembershipModel).where(
                    OrganizationMembershipModel.organization_id == org_id,
                    OrganizationMembershipModel.user_id == principal.user_id,
                    OrganizationMembershipModel.status == "active",
                )
            )
            if org is None or actor is None:
                raise AccessDenied("Active administrator membership required")
            claim = session.scalar(
                select(IdentityClaimModel)
                .where(
                    IdentityClaimModel.id == claim_id,
                    IdentityClaimModel.organization_id == org_id,
                )
                .with_for_update()
            )
            if claim is None or claim.status != "pending":
                raise ClaimConflict("Claim is no longer pending")
            token = None
            invitation = None
            if approve:
                address = (email or claim.email or "").strip().casefold()
                if not address or len(address) > 320:
                    raise ValueError("A delivery email is required")
                token = secrets.token_urlsafe(48)
                invitation = OrganizationInvitationModel(
                    organization_id=org_id,
                    normalized_email=address,
                    bound_issuer=claim.issuer,
                    bound_subject=claim.subject,
                    role=role.value,
                    status="pending",
                    token_digest=_digest(token),
                    invited_by_membership_id=actor.id,
                    created_at=now,
                    expires_at=now
                    + timedelta(hours=settings.identity_invitation_expiry_hours),
                )
                session.add(invitation)
                session.flush()
            claim.status = "approved" if approve else "rejected"
            claim.decided_at = now
            self._audit(
                session, org_id, f"identity.claim.{claim.status}", claim.id, actor
            )
            session.commit()
            return token, invitation
