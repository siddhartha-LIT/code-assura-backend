"""Scoped access must not cross tenants or survive revocation."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.v1 import access as access_routes
from app.auth.dependencies import require_active_membership, require_permission
from app.auth.errors import AccessDenied
from app.auth.models import ActorType, AuthenticatedPrincipal
from app.auth.permissions import Permission
from app.auth.scoped_access import AccessConflict, ScopedAccessService
from app.core.dependencies import get_container
from app.db.base import Base
from app.models.identity import (
    AccessGrantModel,
    AuditEventModel,
    OrganizationMembershipModel,
    OrganizationModel,
    RoleDefinitionModel,
    TeamMembershipModel,
    TeamModel,
    UserModel,
)


def _fixture():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        execution_options={"schema_translate_map": {"identity": None, "oltp": None}},
    )
    Base.metadata.create_all(
        engine,
        tables=[
            OrganizationModel.__table__,
            UserModel.__table__,
            OrganizationMembershipModel.__table__,
            TeamModel.__table__,
            TeamMembershipModel.__table__,
            RoleDefinitionModel.__table__,
            AccessGrantModel.__table__,
            AuditEventModel.__table__,
        ],
    )
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    org, foreign = uuid4(), uuid4()
    owner, member = uuid4(), uuid4()
    with factory.begin() as db:
        db.add_all(
            [
                OrganizationModel(id=org, slug="org-one", display_name="One"),
                OrganizationModel(id=foreign, slug="org-two", display_name="Two"),
                UserModel(id=owner, oidc_issuer="https://issuer", oidc_subject="owner"),
                UserModel(
                    id=member, oidc_issuer="https://issuer", oidc_subject="member"
                ),
            ]
        )
        db.flush()
        db.add_all(
            [
                OrganizationMembershipModel(
                    organization_id=org,
                    user_id=owner,
                    role="organization_owner",
                    status="active",
                ),
                OrganizationMembershipModel(
                    organization_id=org,
                    user_id=member,
                    role="developer",
                    status="active",
                ),
            ]
        )

    def principal(user, roles, tenant=org):
        return AuthenticatedPrincipal(
            subject=str(user),
            issuer="https://issuer",
            actor_type=ActorType.USER,
            user_id=user,
            organization_id=tenant,
            roles=frozenset(roles),
        )

    return (
        factory,
        ScopedAccessService(factory),
        principal(owner, {"organization_owner"}),
        principal(member, {"developer"}),
        member,
        foreign,
    )


def test_direct_grant_expiry_revocation_and_audit():
    factory, service, owner, member, member_id, _ = _fixture()
    role = service.create_role(owner, "reviewer", ["security:manage"])
    assert "security:manage" not in service.effective(member)
    grant = service.grant(
        owner,
        role_id=role.id,
        user_id=member_id,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    assert "security:manage" in service.effective(member)
    with pytest.raises(AccessConflict, match="Equivalent active grant"):
        service.grant(owner, role_id=role.id, user_id=member_id)
    service.revoke(owner, grant.id)
    assert "security:manage" not in service.effective(member)
    with factory() as db:
        assert db.query(AuditEventModel).count() == 3


def test_team_inheritance_and_revocation():
    _, service, owner, member, member_id, _ = _fixture()
    role = service.create_role(owner, "scanner", ["security:manage"])
    team = service.create_team(owner, "Engineering")
    service.set_team_member(owner, team.id, member_id, active=True)
    grant = service.grant(owner, role_id=role.id, team_id=team.id)
    assert "security:manage" in service.effective(member)
    service.set_team_member(owner, team.id, member_id, active=False)
    assert "security:manage" not in service.effective(member)
    service.revoke(owner, grant.id)


def test_foreign_tenant_and_privileged_roles_rejected():
    _, service, owner, member, member_id, foreign = _fixture()
    with pytest.raises(AccessConflict):
        service.create_role(owner, "bad", ["organization:admin"])
    role = service.create_role(owner, "reviewer", ["security:manage"])
    with pytest.raises(AccessConflict):
        service.grant(
            owner,
            role_id=role.id,
            user_id=member_id,
            expires_at=datetime.now(UTC) - timedelta(minutes=1),
        )
    with pytest.raises(AccessConflict):
        service.grant(owner, role_id=role.id, user_id=member_id, component="missing")
    foreign_principal = AuthenticatedPrincipal(
        subject="foreign",
        issuer="https://issuer",
        actor_type=ActorType.USER,
        user_id=member_id,
        organization_id=foreign,
        roles=frozenset({"organization_owner"}),
    )
    with pytest.raises(AccessDenied):
        service.effective(foreign_principal)
    assert "security:manage" not in service.effective(member)


def test_api_tenant_boundary_and_creation(monkeypatch):
    factory, _, owner, member, _, foreign = _fixture()
    monkeypatch.setattr(access_routes, "SessionFactory", factory)
    app = FastAPI()
    app.include_router(access_routes.router)
    app.dependency_overrides[require_active_membership] = lambda: owner
    client = TestClient(app)
    path = f"/identity/organizations/{owner.organization_id}/access"
    assert (
        client.post(
            f"{path}/roles", json={"key": "test_role", "permissions": ["security:read"]}
        ).status_code
        == 201
    )
    assert len(client.get(f"{path}/roles").json()) == 1
    foreign_path = f"/identity/organizations/{foreign}/access/roles"
    assert client.get(foreign_path).status_code == 403
    app.dependency_overrides[require_active_membership] = lambda: member
    assert client.post(f"{path}/teams", json={"name": "Security"}).status_code == 403


def test_existing_permission_dependency_accepts_and_revokes_scoped_grant(monkeypatch):
    factory, service, owner, member, member_id, _ = _fixture()
    monkeypatch.setattr("app.db.session.SessionFactory", factory)
    app = FastAPI()
    app.dependency_overrides[require_active_membership] = lambda: member
    app.dependency_overrides[get_container] = lambda: None

    @app.get("/secured")
    def secured(_principal=Depends(require_permission(Permission.SECURITY_MANAGE))):
        return {"ok": True}

    client = TestClient(app)
    assert client.get("/secured").status_code == 403
    role = service.create_role(owner, "security_delegate", ["security:manage"])
    grant = service.grant(owner, role_id=role.id, user_id=member_id)
    assert client.get("/secured").status_code == 200
    service.revoke(owner, grant.id)
    assert client.get("/secured").status_code == 403


def test_team_members_api_is_tenant_scoped_and_reflects_revocation(monkeypatch):
    factory, service, owner, _, member_id, foreign = _fixture()
    monkeypatch.setattr(access_routes, "SessionFactory", factory)
    team = service.create_team(owner, "Release team")
    service.set_team_member(owner, team.id, member_id, active=True)
    app = FastAPI()
    app.include_router(access_routes.router)
    app.dependency_overrides[require_active_membership] = lambda: owner
    client = TestClient(app)
    path = (
        f"/identity/organizations/{owner.organization_id}"
        f"/access/teams/{team.id}/members"
    )
    assert client.get(path).json() == [
        {"user_id": str(member_id), "status": "active"}
    ]
    foreign_path = path.replace(str(owner.organization_id), str(foreign))
    assert client.get(foreign_path).status_code == 403
    service.set_team_member(owner, team.id, member_id, active=False)
    assert client.get(path).json() == []


def test_scoped_dependency_rejects_mismatched_project_pipeline(monkeypatch):
    _, _, _, member, _, _ = _fixture()
    pipeline_id, actual_project, claimed_project = uuid4(), uuid4(), uuid4()
    container = SimpleNamespace(
        pipelines=SimpleNamespace(
            get=lambda _: SimpleNamespace(project_id=actual_project)
        )
    )
    monkeypatch.setattr(
        ScopedAccessService,
        "effective",
        lambda self, principal, **scope: frozenset({"security:manage"}),
    )
    app = FastAPI()
    app.dependency_overrides[require_active_membership] = lambda: member
    app.dependency_overrides[get_container] = lambda: container

    @app.get("/projects/{project_id}/pipelines/{pipeline_id}/secured")
    def secured(_principal=Depends(require_permission(Permission.SECURITY_MANAGE))):
        return {"ok": True}

    client = TestClient(app)
    base = f"/projects/{actual_project}/pipelines/{pipeline_id}/secured"
    assert client.get(base).status_code == 200
    wrong = f"/projects/{claimed_project}/pipelines/{pipeline_id}/secured"
    assert client.get(wrong).status_code == 403
