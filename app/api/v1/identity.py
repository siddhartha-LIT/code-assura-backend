"""Tenant-scoped invitation administration; no public organization registration."""

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from app.auth.claims import ClaimConflict, IdentityClaimService
from app.auth.dependencies import get_authenticated_principal, require_active_membership
from app.auth.errors import AccessDenied
from app.auth.invitations import InvitationConflict, InvitationGone, InvitationService
from app.auth.memberships import MembershipConflict, MembershipService
from app.auth.models import AuthenticatedPrincipal
from app.auth.permissions import Permission, Role, has_permission
from app.core.config import settings
from app.db.session import SessionFactory
from app.models.identity import (
    AuditEventModel,
    OrganizationInvitationModel,
    OrganizationMembershipModel,
    OrganizationModel,
    UserModel,
)

router = APIRouter(
    prefix="/identity/organizations/{organization_id}", tags=["identity"]
)
platform_router = APIRouter(prefix="/identity/platform", tags=["identity"])
Principal = Annotated[AuthenticatedPrincipal, Depends(require_active_membership)]
PlatformPrincipal = Annotated[
    AuthenticatedPrincipal, Depends(get_authenticated_principal)
]


def _authorized(principal: AuthenticatedPrincipal, organization_id: UUID) -> None:
    if not has_permission(
        principal, Permission.ORGANIZATION_ADMIN, organization_id=organization_id
    ):
        raise HTTPException(
            status_code=403, detail="Organization administration required"
        )


class InvitationCreate(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    issuer: str = Field(min_length=8, max_length=1024)
    subject: str = Field(min_length=1, max_length=255)
    role: Role


class InvitationRead(BaseModel):
    id: UUID
    organization_id: UUID
    normalized_email: str
    bound_issuer: str
    bound_subject: str
    role: str
    status: str
    created_at: datetime
    expires_at: datetime
    accepted_at: datetime | None
    revoked_at: datetime | None


def _read(row: object) -> InvitationRead:
    return InvitationRead.model_validate(row, from_attributes=True)


def _service() -> InvitationService:
    return InvitationService(SessionFactory)


class PlatformOrganizationCreate(BaseModel):
    slug: str = Field(min_length=3, max_length=63, pattern=r"^[a-z][a-z0-9-]{2,62}$")
    display_name: str = Field(min_length=1, max_length=255)
    owner_email: str = Field(min_length=3, max_length=320)
    owner_issuer: str = Field(min_length=8, max_length=1024)
    owner_subject: str = Field(min_length=1, max_length=255)


class OrganizationSettingsUpdate(BaseModel):
    display_name: str = Field(min_length=1, max_length=255)


class MembershipAction(BaseModel):
    action: str = Field(pattern="^(activate|suspend|reactivate|remove)$")


class OwnershipTransfer(BaseModel):
    target_membership_id: UUID


class IdentityClaimDecision(BaseModel):
    approve: bool
    delivery_email: str | None = Field(default=None, max_length=320)
    role: Role = Role.DEVELOPER


def _membership_service() -> MembershipService:
    return MembershipService(SessionFactory)


def _membership_error(error: Exception) -> HTTPException:
    if isinstance(error, AccessDenied):
        return HTTPException(status_code=403, detail=str(error))
    if isinstance(error, MembershipConflict):
        return HTTPException(status_code=409, detail=str(error))
    return HTTPException(status_code=422, detail=str(error))


@platform_router.get("/organizations")
def platform_organizations(
    principal: PlatformPrincipal,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> dict:
    try:
        rows, total = _service().list_organizations(principal, offset, limit)
    except AccessDenied as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    return {
        "items": [
            {
                "id": row.id,
                "slug": row.slug,
                "display_name": row.display_name,
                "status": row.status,
                "created_at": row.created_at,
            }
            for row in rows
        ],
        "total": total,
        "offset": offset,
        "limit": limit,
    }


@platform_router.post("/organizations", status_code=status.HTTP_201_CREATED)
def provision_organization(
    payload: PlatformOrganizationCreate, principal: PlatformPrincipal
) -> dict:
    try:
        organization, invitation, token = _service().provision_organization(
            principal,
            slug=payload.slug,
            display_name=payload.display_name,
            owner_email=payload.owner_email,
            owner_issuer=payload.owner_issuer,
            owner_subject=payload.owner_subject,
        )
    except AccessDenied as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except InvitationConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return {
        "organization": {
            "id": organization.id,
            "slug": organization.slug,
            "display_name": organization.display_name,
            "status": organization.status,
        },
        "first_owner_invitation": _read(invitation),
        "delivery_token": token,
        "delivery": "MANUAL_REQUIRED",
    }


@router.get("/overview")
def overview(organization_id: UUID, principal: Principal) -> dict:
    _authorized(principal, organization_id)
    with SessionFactory() as db:
        org = db.scalar(
            select(OrganizationModel).where(
                OrganizationModel.id == organization_id,
                OrganizationModel.status == "active",
            )
        )
        if org is None:
            raise HTTPException(status_code=404, detail="Organization not found")
        members = (
            db.scalar(
                select(func.count())
                .select_from(OrganizationMembershipModel)
                .where(
                    OrganizationMembershipModel.organization_id == organization_id,
                    OrganizationMembershipModel.status == "active",
                )
            )
            or 0
        )
        pending = (
            db.scalar(
                select(func.count())
                .select_from(OrganizationInvitationModel)
                .where(
                    OrganizationInvitationModel.organization_id == organization_id,
                    OrganizationInvitationModel.status == "pending",
                    OrganizationInvitationModel.expires_at > datetime.now(UTC),
                )
            )
            or 0
        )
        return {
            "id": org.id,
            "slug": org.slug,
            "display_name": org.display_name,
            "status": org.status,
            "active_members": members,
            "pending_invitations": pending,
        }


@router.patch("/settings")
def update_settings(
    organization_id: UUID, payload: OrganizationSettingsUpdate, principal: Principal
) -> dict:
    try:
        _membership_service().rename_organization(
            principal, organization_id, payload.display_name
        )
    except (AccessDenied, MembershipConflict, ValueError) as error:
        raise _membership_error(error) from error
    return overview(organization_id, principal)


@router.post("/members/{membership_id}/actions")
def membership_action(
    organization_id: UUID,
    membership_id: UUID,
    payload: MembershipAction,
    principal: Principal,
) -> dict:
    try:
        _membership_service().change_status(
            principal, organization_id, membership_id, payload.action
        )
    except (AccessDenied, MembershipConflict, ValueError) as error:
        raise _membership_error(error) from error
    return {"status": "updated"}


@router.post("/ownership/transfer")
def transfer_ownership(
    organization_id: UUID, payload: OwnershipTransfer, principal: Principal
) -> dict:
    try:
        _membership_service().transfer_ownership(
            principal, organization_id, payload.target_membership_id
        )
    except (AccessDenied, MembershipConflict, ValueError) as error:
        raise _membership_error(error) from error
    return {"status": "transferred", "reauthentication_required": True}


@router.get("/identity-claims")
def list_identity_claims(
    organization_id: UUID,
    principal: Principal,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> dict:
    try:
        rows, total = IdentityClaimService(SessionFactory).list(
            principal, organization_id, offset, limit
        )
    except AccessDenied as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    return {
        "items": [
            {
                "id": row.id,
                "issuer": row.issuer,
                "subject": row.subject,
                "email": row.email,
                "display_name": row.display_name,
                "status": row.status,
                "created_at": row.created_at,
            }
            for row in rows
        ],
        "total": total,
        "offset": offset,
        "limit": limit,
    }


@router.post("/identity-claims/{claim_id}/decision")
def decide_identity_claim(
    organization_id: UUID,
    claim_id: UUID,
    payload: IdentityClaimDecision,
    principal: Principal,
) -> dict:
    try:
        token, invitation = IdentityClaimService(SessionFactory).decide(
            principal,
            organization_id,
            claim_id,
            payload.approve,
            payload.delivery_email,
            payload.role,
        )
    except AccessDenied as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except ClaimConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return {
        "status": "approved" if payload.approve else "rejected",
        "invitation_id": invitation.id if invitation else None,
        "delivery_token": token,
        "delivery": "MANUAL_REQUIRED" if token else None,
    }


@router.get("/members")
def list_members(
    organization_id: UUID,
    principal: Principal,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    search: Annotated[str | None, Query(max_length=120)] = None,
    status_filter: Annotated[
        str | None,
        Query(alias="status", pattern="^(active|invited|suspended|revoked)$"),
    ] = None,
) -> dict:
    _authorized(principal, organization_id)
    with SessionFactory() as db:
        condition = OrganizationMembershipModel.organization_id == organization_id
        if status_filter:
            condition = condition & (
                OrganizationMembershipModel.status == status_filter
            )
        if search:
            pattern = f"%{search.strip()}%"
            condition = condition & or_(
                UserModel.normalized_email.ilike(pattern),
                UserModel.display_name.ilike(pattern),
            )
        total = (
            db.scalar(
                select(func.count())
                .select_from(OrganizationMembershipModel)
                .join(UserModel, UserModel.id == OrganizationMembershipModel.user_id)
                .where(condition)
            )
            or 0
        )
        rows = db.execute(
            select(OrganizationMembershipModel, UserModel)
            .join(UserModel, UserModel.id == OrganizationMembershipModel.user_id)
            .where(condition)
            .order_by(OrganizationMembershipModel.created_at.desc())
            .offset(offset)
            .limit(limit)
        ).all()
        return {
            "items": [
                {
                    "id": membership.id,
                    "user_id": user.id,
                    "email": user.normalized_email,
                    "display_name": user.display_name,
                    "role": membership.role,
                    "status": membership.status,
                    "last_login_at": user.last_login_at,
                }
                for membership, user in rows
            ],
            "total": total,
            "offset": offset,
            "limit": limit,
        }


@router.get("/audit")
def list_identity_audit(
    organization_id: UUID,
    principal: Principal,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> dict:
    _authorized(principal, organization_id)
    with SessionFactory() as db:
        condition = (
            AuditEventModel.organization_id == organization_id
        ) & AuditEventModel.action.like("identity.%")
        total = (
            db.scalar(
                select(func.count()).select_from(AuditEventModel).where(condition)
            )
            or 0
        )
        rows = db.scalars(
            select(AuditEventModel)
            .where(condition)
            .order_by(AuditEventModel.occurred_at.desc(), AuditEventModel.id.desc())
            .offset(offset)
            .limit(limit)
        ).all()
        return {
            "items": [
                {
                    "id": row.id,
                    "action": row.action,
                    "resource_type": row.resource_type,
                    "resource_id": row.resource_id,
                    "decision": row.decision,
                    "occurred_at": row.occurred_at,
                    "correlation_id": row.correlation_id,
                }
                for row in rows
            ],
            "total": total,
            "offset": offset,
            "limit": limit,
        }


@router.get("/invitations")
def list_invitations(
    organization_id: UUID,
    principal: Principal,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    status_filter: Annotated[
        str | None,
        Query(alias="status", pattern="^(pending|accepted|revoked|expired)$"),
    ] = None,
    search: Annotated[str | None, Query(max_length=120)] = None,
) -> dict:
    try:
        items, total = _service().list(
            principal, organization_id, offset, limit, status_filter, search
        )
    except AccessDenied as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    return {
        "items": [_read(item) for item in items],
        "total": total,
        "offset": offset,
        "limit": limit,
    }


@router.post("/invitations", status_code=status.HTTP_201_CREATED)
def create_invitation(
    organization_id: UUID,
    payload: InvitationCreate,
    principal: Principal,
) -> dict:
    if not settings.oidc_issuer_url or payload.issuer.rstrip(
        "/"
    ) != settings.oidc_issuer_url.rstrip("/"):
        raise HTTPException(
            status_code=422, detail="Issuer must match the configured identity provider"
        )
    try:
        row, token = _service().create(
            principal,
            organization_id,
            email=payload.email,
            issuer=payload.issuer,
            subject=payload.subject,
            role=payload.role,
        )
    except AccessDenied as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except InvitationConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return {
        "invitation": _read(row),
        "delivery_token": token,
        "delivery": "MANUAL_REQUIRED",
    }


@router.post("/invitations/{invitation_id}/revoke", status_code=204)
def revoke_invitation(
    organization_id: UUID,
    invitation_id: UUID,
    principal: Principal,
) -> None:
    try:
        _service().revoke(principal, organization_id, invitation_id)
    except AccessDenied as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except InvitationGone as error:
        raise HTTPException(status_code=410, detail=str(error)) from error


@router.post("/invitations/{invitation_id}/resend")
def resend_invitation(
    organization_id: UUID,
    invitation_id: UUID,
    principal: Principal,
) -> dict:
    try:
        row, token = _service().resend(principal, organization_id, invitation_id)
    except AccessDenied as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except InvitationGone as error:
        raise HTTPException(status_code=410, detail=str(error)) from error
    return {
        "invitation": _read(row),
        "delivery_token": token,
        "delivery": "MANUAL_REQUIRED",
    }
