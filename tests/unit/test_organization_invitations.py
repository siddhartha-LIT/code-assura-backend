"""Verified OIDC binding and single-use tenant invitation regression tests."""

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth.errors import AccessDenied
from app.auth.invitations import InvitationConflict, InvitationGone, InvitationService
from app.auth.models import ActorType, AuthenticatedPrincipal
from app.auth.oidc import OidcClaims
from app.auth.permissions import ROLE_PERMISSIONS, Role
from app.auth.stores import SqlIdentityResolver
from app.core.config import settings
from app.db.base import Base
from app.models.identity import (
    AuditEventModel,
    OrganizationInvitationModel,
    OrganizationMembershipModel,
    OrganizationModel,
    UserModel,
)


def _setup():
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
            OrganizationInvitationModel.__table__,
            AuditEventModel.__table__,
        ],
    )
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    org_id, owner_id = uuid4(), uuid4()
    with factory() as db:
        db.add(OrganizationModel(id=org_id, slug="tenant-a", display_name="Tenant A"))
        db.add(
            UserModel(
                id=owner_id, oidc_issuer="https://id.example", oidc_subject="owner"
            )
        )
        db.add(
            OrganizationMembershipModel(
                organization_id=org_id,
                user_id=owner_id,
                role="organization_owner",
                status="active",
            )
        )
        db.commit()
    owner = AuthenticatedPrincipal(
        subject="owner",
        issuer="https://id.example",
        actor_type=ActorType.USER,
        user_id=owner_id,
        organization_id=org_id,
        roles=frozenset({"organization_owner"}),
    )
    return factory, org_id, owner


def _claims(subject="invitee"):
    return OidcClaims(
        issuer="https://id.example",
        subject=subject,
        audience=("client",),
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )


def test_invitation_is_bound_single_use_and_audited():
    factory, org_id, owner = _setup()
    service = InvitationService(factory)
    row, token = service.create(
        owner,
        org_id,
        email="New@Example.com",
        issuer="https://id.example",
        subject="invitee",
        role=Role.DEVELOPER,
    )
    with factory() as db:
        stored = db.get(OrganizationInvitationModel, row.id)
        assert stored.token_digest != token
        assert stored.normalized_email == "new@example.com"
    with pytest.raises(AccessDenied):
        service.redeem(_claims("wrong-subject"), token)
    service.redeem(_claims(), token)
    principal = asyncio.run(SqlIdentityResolver(factory).resolve(_claims()))
    assert principal.organization_id == org_id
    assert principal.roles == frozenset({"developer"})
    with pytest.raises(InvitationGone):
        service.redeem(_claims(), token)
    with factory() as db:
        assert (
            len(
                db.scalars(
                    select(AuditEventModel).where(
                        AuditEventModel.resource_id == str(row.id)
                    )
                ).all()
            )
            == 2
        )


def test_duplicate_revoke_resend_and_tenant_scope():
    factory, org_id, owner = _setup()
    service = InvitationService(factory)
    row, old_token = service.create(
        owner,
        org_id,
        email="new@example.com",
        issuer="https://id.example",
        subject="invitee",
        role=Role.DEVELOPER,
    )
    with pytest.raises(InvitationConflict):
        service.create(
            owner,
            org_id,
            email="new@example.com",
            issuer="https://id.example",
            subject="invitee",
            role=Role.DEVELOPER,
        )
    with pytest.raises(AccessDenied):
        service.list(owner, uuid4(), 0, 25)
    _, new_token = service.resend(owner, org_id, row.id)
    assert new_token != old_token
    with pytest.raises(InvitationGone):
        service.redeem(_claims(), old_token)
    service.revoke(owner, org_id, row.id)
    with pytest.raises(InvitationGone):
        service.redeem(_claims(), new_token)
    with pytest.raises(AccessDenied):
        service.create(
            owner,
            org_id,
            email="bad@example.com",
            issuer="https://id.example",
            subject="bad",
            role=Role.PLATFORM_ADMIN,
        )


def test_expired_invitation_cannot_redeem():
    factory, org_id, owner = _setup()
    service = InvitationService(factory)
    row, token = service.create(
        owner,
        org_id,
        email="new@example.com",
        issuer="https://id.example",
        subject="invitee",
        role=Role.DEVELOPER,
    )
    with factory() as db:
        stored = db.get(OrganizationInvitationModel, row.id)
        stored.created_at = datetime.now(UTC) - timedelta(hours=74)
        stored.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        db.commit()
    with pytest.raises(InvitationGone):
        service.redeem(_claims(), token)


def test_existing_other_tenant_membership_can_be_added_by_bound_invitation():
    factory, org_id, owner = _setup()
    service = InvitationService(factory)
    row, token = service.create(
        owner,
        org_id,
        email="new@example.com",
        issuer="https://id.example",
        subject="invitee",
        role=Role.DEVELOPER,
    )
    other_org = uuid4()
    with factory() as db:
        db.add(
            OrganizationModel(id=other_org, slug="tenant-b", display_name="Tenant B")
        )
        user = UserModel(oidc_issuer="https://id.example", oidc_subject="invitee")
        db.add(user)
        db.flush()
        db.add(
            OrganizationMembershipModel(
                organization_id=other_org,
                user_id=user.id,
                role="developer",
                status="active",
            )
        )
        db.commit()
    service.redeem(_claims(), token)
    with factory() as db:
        assert db.get(OrganizationInvitationModel, row.id).status == "accepted"
        assert (
            db.scalar(
                select(OrganizationMembershipModel).where(
                    OrganizationMembershipModel.organization_id == org_id,
                    OrganizationMembershipModel.user_id == user.id,
                )
            ).status
            == "active"
        )
        assert (
            db.scalar(
                select(OrganizationMembershipModel).where(
                    OrganizationMembershipModel.organization_id == other_org,
                    OrganizationMembershipModel.user_id == user.id,
                )
            ).status
            == "active"
        )


def test_platform_provisioning_is_authorized_atomic_and_first_owner_bound(monkeypatch):
    factory, org_id, owner = _setup()
    monkeypatch.setattr(settings, "oidc_issuer_url", "https://id.example")
    platform_id = uuid4()
    with factory() as db:
        db.add(
            OrganizationModel(
                id=platform_id, slug="platform-admin", display_name="Platform"
            )
        )
        admin = UserModel(
            oidc_issuer="https://id.example", oidc_subject="platform-admin"
        )
        db.add(admin)
        db.flush()
        db.add(
            OrganizationMembershipModel(
                organization_id=platform_id,
                user_id=admin.id,
                role="platform_admin",
                status="active",
            )
        )
        db.commit()
        admin_id = admin.id
    principal = AuthenticatedPrincipal(
        subject="platform-admin",
        issuer="https://id.example",
        actor_type=ActorType.USER,
        user_id=admin_id,
        organization_id=platform_id,
        roles=frozenset({"platform_admin"}),
    )
    service = InvitationService(factory)
    assert not ROLE_PERMISSIONS[Role.PLATFORM_ADMIN]
    with pytest.raises(AccessDenied):
        service.list_organizations(owner, 0, 25)
    with pytest.raises(ValueError):
        service.provision_organization(
            principal,
            slug="new-tenant",
            display_name="New",
            owner_email="first@example.com",
            owner_issuer="https://other.example",
            owner_subject="first-owner",
        )
    org, invite, token = service.provision_organization(
        principal,
        slug="new-tenant",
        display_name="New",
        owner_email="first@example.com",
        owner_issuer="https://id.example",
        owner_subject="first-owner",
    )
    assert invite.organization_id == org.id
    assert invite.role == "organization_owner"
    with factory() as db:
        assert db.get(OrganizationInvitationModel, invite.id).token_digest != token
        assert (
            len(
                db.scalars(
                    select(AuditEventModel).where(
                        AuditEventModel.organization_id == org.id
                    )
                ).all()
            )
            == 1
        )
    with pytest.raises(InvitationConflict):
        service.provision_organization(
            principal,
            slug="new-tenant",
            display_name="Duplicate",
            owner_email="second@example.com",
            owner_issuer="https://id.example",
            owner_subject="second",
        )
    with pytest.raises(AccessDenied):
        service.redeem(_claims("wrong-owner"), token)
    service.redeem(_claims("first-owner"), token)
    resolved = asyncio.run(SqlIdentityResolver(factory).resolve(_claims("first-owner")))
    assert resolved.organization_id == org.id
    assert resolved.roles == frozenset({"organization_owner"})
    with pytest.raises(InvitationGone):
        service.redeem(_claims("first-owner"), token)
