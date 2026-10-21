import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth.oidc import OidcClaims
from app.auth.sessions import SessionRecord
from app.auth.stores import SqlIdentityResolver, SqlSessionStore
from app.db.base import Base
from app.models.identity import (
    AuthSessionModel,
    OrganizationMembershipModel,
    OrganizationModel,
    UserModel,
)


def _database():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        execution_options={
            "schema_translate_map": {"identity": None, "oltp": None}
        },
    )
    Base.metadata.create_all(
        engine,
        tables=[
            OrganizationModel.__table__,
            UserModel.__table__,
            OrganizationMembershipModel.__table__,
            AuthSessionModel.__table__,
        ],
    )
    return sessionmaker(bind=engine, expire_on_commit=False)


def test_preprovisioned_identity_creates_digest_only_persistent_session() -> None:
    async def scenario() -> None:
        factory = _database()
        organization_id, user_id, membership_id = uuid4(), uuid4(), uuid4()
        with factory() as database:
            database.add(
                OrganizationModel(
                    id=organization_id,
                    slug="engineering",
                    display_name="Engineering",
                    status="active",
                )
            )
            database.add(
                UserModel(
                    id=user_id,
                    oidc_issuer="https://identity.example.com",
                    oidc_subject="subject-1",
                    normalized_email="engineer@example.com",
                    display_name="Demo Engineer",
                    status="active",
                )
            )
            database.add(
                OrganizationMembershipModel(
                    id=membership_id,
                    organization_id=organization_id,
                    user_id=user_id,
                    role="devops_engineer",
                    status="active",
                )
            )
            database.commit()

        resolver = SqlIdentityResolver(factory)
        principal = await resolver.resolve(
            OidcClaims(
                issuer="https://identity.example.com",
                subject="subject-1",
                audience=("orvion-client",),
                expires_at=datetime.now(UTC) + timedelta(hours=1),
            )
        )
        assert principal.organization_id == organization_id
        assert principal.organization_name == "Engineering"
        store = SqlSessionStore(factory)
        record = SessionRecord(
            id=uuid4(),
            token_digest="a" * 64,
            principal=principal,
            csrf_digest="b" * 64,
            created_at=datetime.now(UTC),
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
        await store.create(record)
        loaded = await store.get_by_token_digest("a" * 64)
        assert loaded is not None
        assert loaded.principal.roles == frozenset({"devops_engineer"})
        assert loaded.principal.organization_name == "Engineering"
        with factory() as database:
            row = database.get(AuthSessionModel, record.id)
            assert row is not None
            assert row.provider_token_envelope_ciphertext is None
            assert not hasattr(row, "access_token")
        await store.revoke(record.id, revoked_at=datetime.now(UTC))
        assert (await store.get_by_token_digest("a" * 64)).revoked_at is not None

    asyncio.run(scenario())
