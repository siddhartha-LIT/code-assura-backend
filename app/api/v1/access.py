"""Organization-owned teams, immutable role definitions and scoped grants."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.auth.dependencies import require_active_membership
from app.auth.errors import AccessDenied
from app.auth.models import AuthenticatedPrincipal
from app.auth.permissions import Permission, has_permission
from app.auth.scoped_access import AccessConflict, ScopedAccessService
from app.db.session import SessionFactory
from app.models.identity import (
    AccessGrantModel,
    RoleDefinitionModel,
    TeamMembershipModel,
    TeamModel,
)

router = APIRouter(
    prefix="/identity/organizations/{organization_id}/access", tags=["identity"]
)
Principal = Annotated[AuthenticatedPrincipal, Depends(require_active_membership)]


class RoleCreate(BaseModel):
    key: str = Field(min_length=2, max_length=80, pattern=r"^[a-z][a-z0-9_.-]+$")
    description: str = Field(default="", max_length=255)
    permissions: list[Permission] = Field(min_length=1)


class TeamCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)


class GrantCreate(BaseModel):
    role_id: UUID
    user_id: UUID | None = None
    team_id: UUID | None = None
    project_id: UUID | None = None
    component_id: UUID | None = None
    environment: str | None = Field(default=None, min_length=1, max_length=120)
    expires_at: datetime | None = None


def _tenant(principal: AuthenticatedPrincipal, organization_id: UUID) -> None:
    if principal.organization_id != organization_id:
        raise HTTPException(status_code=403, detail="Organization access denied")


def _admin(principal: AuthenticatedPrincipal, organization_id: UUID) -> None:
    _tenant(principal, organization_id)
    if not has_permission(
        principal, Permission.ORGANIZATION_ADMIN, organization_id=organization_id
    ):
        raise HTTPException(
            status_code=403, detail="Organization administration required"
        )


def _service() -> ScopedAccessService:
    return ScopedAccessService(SessionFactory)


def _error(exc: Exception) -> HTTPException:
    if isinstance(exc, AccessDenied):
        return HTTPException(status_code=403, detail=str(exc))
    return HTTPException(status_code=409, detail=str(exc))


@router.get("/permissions")
def list_permissions(organization_id: UUID, principal: Principal):
    _admin(principal, organization_id)
    non_delegable = {
        Permission.ORGANIZATION_ADMIN,
        Permission.MEMBERSHIP_MANAGE,
    }
    return [item.value for item in Permission if item not in non_delegable]


@router.get("/roles")
def list_roles(
    organization_id: UUID,
    principal: Principal,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    _admin(principal, organization_id)
    with SessionFactory() as session:
        rows = session.scalars(
            select(RoleDefinitionModel)
            .where(
                RoleDefinitionModel.organization_id == organization_id,
            )
            .order_by(RoleDefinitionModel.key)
            .offset(offset)
            .limit(limit)
        ).all()
        return [
            {
                "id": str(row.id),
                "key": row.key,
                "description": row.description,
                "permissions": row.permissions,
                "status": row.status,
            }
            for row in rows
        ]


@router.post("/roles", status_code=201)
def create_role(organization_id: UUID, body: RoleCreate, principal: Principal):
    _admin(principal, organization_id)
    try:
        row = _service().create_role(
            principal,
            body.key,
            [item.value for item in body.permissions],
            body.description,
        )
    except (AccessConflict, AccessDenied) as exc:
        raise _error(exc) from exc
    return {"id": str(row.id), "key": row.key, "permissions": row.permissions}


@router.get("/teams")
def list_teams(
    organization_id: UUID,
    principal: Principal,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    _admin(principal, organization_id)
    with SessionFactory() as session:
        rows = session.scalars(
            select(TeamModel)
            .where(
                TeamModel.organization_id == organization_id,
            )
            .order_by(TeamModel.name)
            .offset(offset)
            .limit(limit)
        ).all()
        return [
            {"id": str(row.id), "name": row.name, "status": row.status} for row in rows
        ]


@router.post("/teams", status_code=201)
def create_team(organization_id: UUID, body: TeamCreate, principal: Principal):
    _admin(principal, organization_id)
    try:
        row = _service().create_team(principal, body.name.strip())
    except (AccessConflict, AccessDenied) as exc:
        raise _error(exc) from exc
    return {"id": str(row.id), "name": row.name}


@router.put("/teams/{team_id}/members/{user_id}")
def set_team_member(
    organization_id: UUID,
    team_id: UUID,
    user_id: UUID,
    principal: Principal,
    active: bool = True,
):
    _admin(principal, organization_id)
    try:
        _service().set_team_member(principal, team_id, user_id, active=active)
    except (AccessConflict, AccessDenied) as exc:
        raise _error(exc) from exc
    return {"status": "active" if active else "revoked"}


@router.get("/teams/{team_id}/members")
def list_team_members(
    organization_id: UUID,
    team_id: UUID,
    principal: Principal,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    _admin(principal, organization_id)
    with SessionFactory() as session:
        team = session.scalar(
            select(TeamModel.id).where(
                TeamModel.id == team_id,
                TeamModel.organization_id == organization_id,
            )
        )
        if team is None:
            raise HTTPException(status_code=404, detail="Team unavailable")
        rows = session.scalars(
            select(TeamMembershipModel)
            .where(
                TeamMembershipModel.organization_id == organization_id,
                TeamMembershipModel.team_id == team_id,
                TeamMembershipModel.status == "active",
            )
            .order_by(TeamMembershipModel.user_id)
            .offset(offset)
            .limit(limit)
        ).all()
        return [{"user_id": str(row.user_id), "status": row.status} for row in rows]


@router.get("/grants")
def list_grants(
    organization_id: UUID,
    principal: Principal,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    _admin(principal, organization_id)
    with SessionFactory() as session:
        rows = session.scalars(
            select(AccessGrantModel)
            .where(
                AccessGrantModel.organization_id == organization_id,
            )
            .order_by(AccessGrantModel.created_at.desc())
            .offset(offset)
            .limit(limit)
        ).all()
        return [
            {
                "id": str(row.id),
                "role_id": str(row.role_id),
                "user_id": str(row.user_id) if row.user_id else None,
                "team_id": str(row.team_id) if row.team_id else None,
                "project_id": row.project_id,
                "component_id": row.component_id,
                "environment": row.environment,
                "expires_at": row.expires_at,
                "revoked_at": row.revoked_at,
            }
            for row in rows
        ]


@router.post("/grants", status_code=201)
def create_grant(organization_id: UUID, body: GrantCreate, principal: Principal):
    _tenant(principal, organization_id)
    try:
        row = _service().grant(
            principal,
            role_id=body.role_id,
            user_id=body.user_id,
            team_id=body.team_id,
            project=str(body.project_id) if body.project_id else None,
            component=str(body.component_id) if body.component_id else None,
            environment=body.environment,
            expires_at=body.expires_at,
        )
    except (AccessConflict, AccessDenied) as exc:
        raise _error(exc) from exc
    return {"id": str(row.id)}


@router.delete("/grants/{grant_id}", status_code=204)
def revoke_grant(organization_id: UUID, grant_id: UUID, principal: Principal):
    _tenant(principal, organization_id)
    try:
        _service().revoke(principal, grant_id)
    except (AccessConflict, AccessDenied) as exc:
        raise _error(exc) from exc


@router.get("/effective")
def effective_access(
    organization_id: UUID,
    principal: Principal,
    project_id: UUID | None = None,
    component_id: UUID | None = None,
    environment: str | None = None,
):
    _tenant(principal, organization_id)
    try:
        permissions = _service().effective(
            principal,
            project=str(project_id) if project_id else None,
            component=str(component_id) if component_id else None,
            environment=environment,
        )
    except (AccessConflict, AccessDenied) as exc:
        raise _error(exc) from exc
    return {
        "permissions": sorted(permissions),
        "project_id": project_id,
        "component_id": component_id,
        "environment": environment,
    }
