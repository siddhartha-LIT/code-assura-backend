import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth.demo import (
    DemoAuthenticationService,
    hash_demo_password,
    verify_demo_password,
)
from app.auth.errors import AccessDenied
from app.auth.stores import SqlSessionStore
from app.db.base import Base
from app.models.identity import (
    AuditEventModel,
    AuthSessionModel,
    DemoPasswordCredentialModel,
    OrganizationMembershipModel,
    OrganizationModel,
    ServicePrincipalModel,
    UserModel,
)


def _database():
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
            DemoPasswordCredentialModel.__table__,
            AuthSessionModel.__table__,
            ServicePrincipalModel.__table__,
            AuditEventModel.__table__,
        ],
    )
    return sessionmaker(bind=engine, expire_on_commit=False)


def _seed(factory, *, now: datetime, expires_in: timedelta = timedelta(hours=2)):
    organization_id, user_id, membership_id, credential_id = (
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
    )
    with factory.begin() as database:
        database.add(
            OrganizationModel(
                id=organization_id,
                slug="lohiya-intelligent-technologies",
                display_name="Lohiya Intelligent Technologies",
                status="active",
            )
        )
        database.add(
            UserModel(
                id=user_id,
                oidc_issuer="urn:codeassura:demo-auth",
                oidc_subject=str(uuid4()),
                normalized_email="demo@example.com",
                display_name="Demo User",
                status="active",
            )
        )
        database.add(
            OrganizationMembershipModel(
                id=membership_id,
                organization_id=organization_id,
                user_id=user_id,
                role="developer",
                status="active",
            )
        )
        database.flush()
        database.add(
            DemoPasswordCredentialModel(
                id=credential_id,
                organization_id=organization_id,
                user_id=user_id,
                membership_id=membership_id,
                normalized_username="demo@example.com",
                password_hash=hash_demo_password("correct horse battery staple"),
                expires_at=now + expires_in,
                created_by_membership_id=membership_id,
            )
        )
    return credential_id


def test_scrypt_password_hash_is_salted_and_verifiable() -> None:
    first = hash_demo_password("correct horse battery staple")
    second = hash_demo_password("correct horse battery staple")
    assert first != second
    assert verify_demo_password("correct horse battery staple", first)
    assert not verify_demo_password("incorrect password value", first)
    assert "correct horse" not in first


def test_demo_login_uses_normal_session_and_feature_disable_invalidates_it() -> None:
    async def scenario() -> None:
        now = datetime(2026, 12, 1, 10, tzinfo=UTC)
        factory = _database()
        credential_id = _seed(factory, now=now)
        enabled_store = SqlSessionStore(
            factory,
            demo_sessions_enabled=True,
            now=lambda: now,
        )
        service = DemoAuthenticationService(
            factory, enabled_store, now=lambda: now
        )
        result = await service.authenticate(
            "DEMO@example.com", "correct horse battery staple"
        )
        assert result.session.authentication_method == "demo"
        assert result.session.demo_credential_id == credential_id
        assert await enabled_store.get_by_token_digest(result.session.token_digest)

        disabled_store = SqlSessionStore(factory, demo_sessions_enabled=False)
        assert (
            await disabled_store.get_by_token_digest(result.session.token_digest)
            is None
        )

    asyncio.run(scenario())


def test_invalid_or_expired_demo_credential_is_rejected_generically() -> None:
    async def scenario() -> None:
        now = datetime(2026, 12, 1, 10, tzinfo=UTC)
        factory = _database()
        _seed(factory, now=now, expires_in=timedelta(seconds=-1))
        service = DemoAuthenticationService(
            factory,
            SqlSessionStore(factory, demo_sessions_enabled=True),
            now=lambda: now,
        )
        for identifier, password in (
            ("missing@example.com", "any invalid password"),
            ("demo@example.com", "correct horse battery staple"),
        ):
            with pytest.raises(AccessDenied, match="Invalid username or password"):
                await service.authenticate(identifier, password)

    asyncio.run(scenario())
