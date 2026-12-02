"""Focused membership and restricted identity regression tests."""

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth.claims import IdentityClaimService
from app.auth.errors import AccessDenied
from app.auth.memberships import MembershipConflict, MembershipService
from app.auth.models import ActorType, AuthenticatedPrincipal
from app.auth.oidc import OidcClaims
from app.auth.permissions import Role
from app.auth.sessions import digest_session_token
from app.auth.stores import SqlSessionStore
from app.db.base import Base
from app.models.identity import (
    AuditEventModel,
    AuthSessionModel,
    IdentityClaimModel,
    OrganizationInvitationModel,
    OrganizationMembershipModel,
    OrganizationModel,
    PendingIdentitySessionModel,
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
            AuthSessionModel.__table__,
            PendingIdentitySessionModel.__table__,
            IdentityClaimModel.__table__,
            AuditEventModel.__table__,
        ],
    )
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    org_id, owner_id, member_id = uuid4(), uuid4(), uuid4()
    with factory() as db:
        db.add(OrganizationModel(id=org_id, slug="tenant-a", display_name="Tenant A"))
        db.add_all(
            [
                UserModel(
                    id=owner_id, oidc_issuer="https://id.example", oidc_subject="owner"
                ),
                UserModel(
                    id=member_id,
                    oidc_issuer="https://id.example",
                    oidc_subject="member",
                ),
            ]
        )
        owner_membership = OrganizationMembershipModel(
            organization_id=org_id,
            user_id=owner_id,
            role="organization_owner",
            status="active",
        )
        member_membership = OrganizationMembershipModel(
            organization_id=org_id,
            user_id=member_id,
            role="developer",
            status="active",
        )
        db.add_all([owner_membership, member_membership])
        db.commit()
    owner = AuthenticatedPrincipal(
        subject="owner",
        issuer="https://id.example",
        actor_type=ActorType.USER,
        user_id=owner_id,
        organization_id=org_id,
        roles=frozenset({"organization_owner"}),
    )
    return factory, org_id, owner, owner_membership.id, member_membership.id


def test_member_lifecycle_and_last_owner_protection():
    factory, org_id, owner, owner_membership, member_membership = _setup()
    service = MembershipService(factory)
    with pytest.raises(MembershipConflict, match="Last active owner"):
        service.change_status(owner, org_id, owner_membership, "suspend")
    service.change_status(owner, org_id, member_membership, "suspend")
    service.change_status(owner, org_id, member_membership, "reactivate")
    service.change_status(owner, org_id, member_membership, "remove")
    with factory() as db:
        assert (
            db.get(OrganizationMembershipModel, member_membership).status == "revoked"
        )
        assert len(db.scalars(select(AuditEventModel)).all()) == 3


def test_unverified_invited_member_cannot_be_activated():
    factory, org_id, owner, _, member_membership = _setup()
    with factory() as db:
        db.get(OrganizationMembershipModel, member_membership).status = "invited"
        db.commit()
    with pytest.raises(MembershipConflict, match="Verified invitation"):
        MembershipService(factory).change_status(
            owner, org_id, member_membership, "activate"
        )


def test_ownership_transfer_and_cross_tenant_denial():
    factory, org_id, owner, owner_membership, member_membership = _setup()
    service = MembershipService(factory)
    with pytest.raises((AccessDenied, MembershipConflict)):
        service.change_status(owner, uuid4(), member_membership, "suspend")
    service.transfer_ownership(owner, org_id, member_membership)
    with factory() as db:
        assert (
            db.get(OrganizationMembershipModel, owner_membership).role
            == "devops_engineer"
        )
        assert (
            db.get(OrganizationMembershipModel, member_membership).role
            == "organization_owner"
        )


def test_verified_pending_identity_requires_admin_approval():
    factory, org_id, owner, _, _ = _setup()
    store = SqlSessionStore(factory)
    claims = OidcClaims(
        issuer="https://id.example",
        subject="new-person",
        audience=("client",),
        expires_at=datetime.now(UTC) + timedelta(hours=1),
        email="new@example.com",
    )
    asyncio.run(
        store.create_pending(
            "pending-secret", claims, datetime.now(UTC) + timedelta(minutes=5)
        )
    )
    assert asyncio.run(store.pending_workspaces("pending-secret")) == []
    service = IdentityClaimService(factory)
    claim_id = service.request("pending-secret", org_id)
    assert service.request("pending-secret", org_id) == claim_id
    with factory() as db:
        assert db.get(IdentityClaimModel, claim_id).status == "pending"
        assert db.get(IdentityClaimModel, claim_id).subject == "new-person"
    token, invitation = service.decide(
        owner, org_id, claim_id, True, None, Role.DEVELOPER
    )
    assert token and invitation.bound_subject == "new-person"
    outsider = AuthenticatedPrincipal(
        subject="outsider",
        issuer="https://id.example",
        actor_type=ActorType.USER,
        user_id=uuid4(),
        organization_id=uuid4(),
        roles=frozenset({"organization_owner"}),
    )
    with pytest.raises(AccessDenied):
        service.list(outsider, org_id, 0, 25)
    with pytest.raises(AccessDenied):
        service.decide(outsider, org_id, claim_id, False, None, Role.DEVELOPER)
    with factory() as db:
        pending = db.get(
            PendingIdentitySessionModel, digest_session_token("pending-secret")
        )
        pending.created_at = datetime.now(UTC) - timedelta(minutes=20)
        pending.expires_at = datetime.now(UTC) - timedelta(minutes=10)
        db.commit()
    with pytest.raises(AccessDenied):
        service.request("pending-secret", org_id)


def test_workspace_selection_single_use_switch_and_suspension():
    factory, org_id, owner, _, member_membership = _setup()
    store = SqlSessionStore(factory)
    now = datetime.now(UTC)
    claims = OidcClaims(
        issuer="https://id.example",
        subject="member",
        audience=("client",),
        expires_at=now + timedelta(hours=1),
    )
    asyncio.run(
        store.create_pending("pending-member", claims, now + timedelta(minutes=5))
    )
    first = asyncio.run(
        store.select_pending(
            "pending-member",
            org_id,
            "first-session",
            "first-csrf",
            now,
            timedelta(hours=8),
        )
    )
    with pytest.raises(AccessDenied):
        asyncio.run(
            store.select_pending(
                "pending-member",
                org_id,
                "replay",
                "replay-csrf",
                now,
                timedelta(hours=8),
            )
        )
    assert asyncio.run(store.get_by_token_digest(digest_session_token("first-session")))
    second_org = uuid4()
    with factory() as db:
        db.add(
            OrganizationModel(id=second_org, slug="tenant-b", display_name="Tenant B")
        )
        db.add(
            OrganizationMembershipModel(
                organization_id=second_org,
                user_id=db.get(OrganizationMembershipModel, member_membership).user_id,
                role="developer",
                status="active",
            )
        )
        db.commit()
    second = asyncio.run(
        store.switch_organization(
            first, second_org, "second-session", "second-csrf", now
        )
    )
    assert second.principal.organization_id == second_org
    assert (
        asyncio.run(store.get_by_token_digest(digest_session_token("first-session")))
        is None
    )
    assert asyncio.run(
        store.get_by_token_digest(digest_session_token("second-session"))
    )
    with factory() as db:
        target = db.scalar(
            select(OrganizationMembershipModel).where(
                OrganizationMembershipModel.organization_id == second_org,
            )
        )
        second_membership = target.id
    second_owner = AuthenticatedPrincipal(
        subject="other-owner",
        issuer="https://id.example",
        actor_type=ActorType.USER,
        user_id=owner.user_id,
        organization_id=second_org,
        roles=frozenset({"organization_owner"}),
    )
    with factory() as db:
        db.add(
            OrganizationMembershipModel(
                organization_id=second_org,
                user_id=owner.user_id,
                role="organization_owner",
                status="active",
            )
        )
        db.commit()
    MembershipService(factory).change_status(
        second_owner, second_org, second_membership, "suspend"
    )
    assert (
        asyncio.run(store.get_by_token_digest(digest_session_token("second-session")))
        is None
    )
