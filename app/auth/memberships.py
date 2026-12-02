"""Tenant-scoped membership administration and ownership safeguards."""

from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.auth.errors import AccessDenied, AuthError
from app.auth.models import ActorType, AuthenticatedPrincipal
from app.auth.permissions import Permission, Role, has_permission
from app.core.observability import CORRELATION_ID
from app.models.identity import (
    AuditEventModel,
    AuthSessionModel,
    OrganizationInvitationModel,
    OrganizationMembershipModel,
    OrganizationModel,
    UserModel,
)


class MembershipConflict(AuthError):
    pass


class MembershipService:
    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self._session_factory = session_factory

    @staticmethod
    def _actor(
        session: Session, principal: AuthenticatedPrincipal, org_id: UUID
    ) -> OrganizationMembershipModel:
        if (
            principal.actor_type is not ActorType.USER
            or principal.user_id is None
            or not has_permission(
                principal, Permission.MEMBERSHIP_MANAGE, organization_id=org_id
            )
        ):
            raise AccessDenied("Membership administration required")
        actor = session.scalar(
            select(OrganizationMembershipModel).where(
                OrganizationMembershipModel.organization_id == org_id,
                OrganizationMembershipModel.user_id == principal.user_id,
                OrganizationMembershipModel.status == "active",
            )
        )
        if actor is None:
            raise AccessDenied("Active membership required")
        return actor

    @staticmethod
    def _audit(
        session: Session, actor: OrganizationMembershipModel, action: str, target: UUID
    ) -> None:
        session.add(
            AuditEventModel(
                organization_id=actor.organization_id,
                actor_type="user",
                actor_membership_id=actor.id,
                actor_user_id=actor.user_id,
                action=action,
                resource_type="organization_membership",
                resource_id=str(target),
                decision="allowed",
                sanitized_metadata={},
                correlation_id=CORRELATION_ID.get() or None,
            )
        )

    @staticmethod
    def _lock_organization(session: Session, org_id: UUID) -> OrganizationModel:
        org = session.scalar(
            select(OrganizationModel)
            .where(OrganizationModel.id == org_id)
            .with_for_update()
        )
        if org is None or org.status != "active":
            raise MembershipConflict("Organization unavailable")
        return org

    @staticmethod
    def _target(
        session: Session, org_id: UUID, membership_id: UUID
    ) -> OrganizationMembershipModel:
        target = session.scalar(
            select(OrganizationMembershipModel)
            .where(
                OrganizationMembershipModel.organization_id == org_id,
                OrganizationMembershipModel.id == membership_id,
            )
            .with_for_update()
        )
        if target is None:
            raise MembershipConflict("Membership unavailable")
        return target

    @staticmethod
    def _revoke_sessions(session: Session, membership_id: UUID) -> None:
        session.execute(
            update(AuthSessionModel)
            .where(
                AuthSessionModel.membership_id == membership_id,
                AuthSessionModel.revoked_at.is_(None),
            )
            .values(revoked_at=datetime.now(UTC))
        )

    def change_status(
        self,
        principal: AuthenticatedPrincipal,
        org_id: UUID,
        membership_id: UUID,
        action: str,
    ) -> None:
        transitions = {
            "suspend": ("active", "suspended"),
            "reactivate": ("suspended", "active"),
            "remove": ("active", "revoked"),
            "activate": ("invited", "active"),
        }
        if action not in transitions:
            raise ValueError("Unsupported membership action")
        old, new = transitions[action]
        with self._session_factory() as session:
            self._lock_organization(session, org_id)
            actor = self._actor(session, principal, org_id)
            target = self._target(session, org_id, membership_id)
            if target.status != old:
                raise MembershipConflict("Membership state changed")
            if target.role == Role.PLATFORM_ADMIN.value:
                raise AccessDenied("Platform authority cannot be managed here")
            if action == "activate":
                user = session.get(UserModel, target.user_id)
                if user is None or user.status != "active":
                    raise MembershipConflict(
                        "Verified invitation required for activation"
                    )
                verified_invitation = session.scalar(
                    select(OrganizationInvitationModel.id).where(
                        OrganizationInvitationModel.organization_id == org_id,
                        OrganizationInvitationModel.accepted_user_id == target.user_id,
                        OrganizationInvitationModel.bound_issuer == user.oidc_issuer,
                        OrganizationInvitationModel.bound_subject == user.oidc_subject,
                        OrganizationInvitationModel.role == target.role,
                        OrganizationInvitationModel.status == "accepted",
                    )
                )
                if not verified_invitation:
                    raise MembershipConflict(
                        "Verified invitation required for activation"
                    )
            if target.role == Role.ORGANIZATION_OWNER.value and action in {
                "suspend",
                "remove",
            }:
                owner_count = (
                    session.scalar(
                        select(func.count())
                        .select_from(OrganizationMembershipModel)
                        .where(
                            OrganizationMembershipModel.organization_id == org_id,
                            OrganizationMembershipModel.role
                            == Role.ORGANIZATION_OWNER.value,
                            OrganizationMembershipModel.status == "active",
                        )
                    )
                    or 0
                )
                if owner_count <= 1:
                    raise MembershipConflict("Last active owner cannot be removed")
            target.status = new
            if new != "active":
                self._revoke_sessions(session, target.id)
            self._audit(session, actor, f"identity.membership.{action}", target.id)
            session.commit()

    def transfer_ownership(
        self, principal: AuthenticatedPrincipal, org_id: UUID, target_id: UUID
    ) -> None:
        with self._session_factory() as session:
            self._lock_organization(session, org_id)
            actor = self._actor(session, principal, org_id)
            if actor.role != Role.ORGANIZATION_OWNER.value:
                raise AccessDenied("Only an active owner may transfer ownership")
            target = self._target(session, org_id, target_id)
            if target.id == actor.id or target.status != "active":
                raise MembershipConflict("Select another active member")
            if target.role == Role.PLATFORM_ADMIN.value:
                raise AccessDenied("Platform authority is separate")
            target.role = Role.ORGANIZATION_OWNER.value
            actor.role = Role.DEVOPS_ENGINEER.value
            self._revoke_sessions(session, actor.id)
            self._revoke_sessions(session, target.id)
            self._audit(session, actor, "identity.ownership.transferred", target.id)
            session.commit()

    def rename_organization(
        self, principal: AuthenticatedPrincipal, org_id: UUID, display_name: str
    ) -> None:
        if not display_name.strip() or len(display_name.strip()) > 255:
            raise ValueError("Valid organization name required")
        with self._session_factory() as session:
            org = self._lock_organization(session, org_id)
            actor = self._actor(session, principal, org_id)
            if actor.role != Role.ORGANIZATION_OWNER.value:
                raise AccessDenied("Only an owner may update organization settings")
            org.display_name = display_name.strip()
            org.updated_at = datetime.now(UTC)
            self._audit(session, actor, "identity.organization.renamed", org_id)
            session.commit()
