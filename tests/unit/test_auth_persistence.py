import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth.flow import AuthorizationRequest
from app.auth.oidc import OidcClaims
from app.auth.sessions import SessionRecord
from app.auth.stores import (
    SqlAuthorizationRequestStore,
    SqlIdentityResolver,
    SqlSessionStore,
)
from app.db.base import Base
from app.models.identity import (
    AuditEventModel,
    AuthSessionModel,
    OidcAuthorizationRequestModel,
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
            AuthSessionModel.__table__,
            OidcAuthorizationRequestModel.__table__,
            ServicePrincipalModel.__table__,
            AuditEventModel.__table__,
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
            assert [
                event.action for event in database.query(AuditEventModel).all()
            ] == ["auth.session.created"]
        await store.revoke(record.id, revoked_at=datetime.now(UTC))
        assert await store.get_by_token_digest("a" * 64) is None
        with factory() as database:
            assert [
                event.action for event in database.query(AuditEventModel).all()
            ] == ["auth.session.created", "auth.session.revoked"]

        clock = [record.created_at]
        idle_store = SqlSessionStore(factory, now=lambda: clock[0])
        tracked = SessionRecord(
            id=uuid4(), token_digest="c" * 64, principal=principal,
            csrf_digest="d" * 64, created_at=clock[0],
            expires_at=clock[0] + timedelta(hours=2),
        )
        await idle_store.create(tracked)
        clock[0] += timedelta(minutes=1)
        assert await idle_store.get_by_token_digest(tracked.token_digest)
        with factory() as database:
            assert database.get(AuthSessionModel, tracked.id).last_seen_at.replace(
                tzinfo=UTC
            ) == tracked.created_at
        clock[0] += timedelta(minutes=5)
        assert await idle_store.get_by_token_digest(tracked.token_digest)
        with factory() as database:
            seen = database.get(AuthSessionModel, tracked.id).last_seen_at
            assert seen.replace(tzinfo=UTC) == clock[0]
        clock[0] += timedelta(minutes=31)
        assert await idle_store.get_by_token_digest(tracked.token_digest) is None

        # Sessions issued before idle tracking continue until their absolute expiry.
        legacy = SessionRecord(
            id=uuid4(), token_digest="e" * 64, principal=principal,
            csrf_digest="f" * 64, created_at=record.created_at,
            expires_at=record.created_at + timedelta(hours=2),
        )
        await idle_store.create(legacy)
        with factory() as database:
            database.get(AuthSessionModel, legacy.id).client_metadata = {}
            database.commit()
        assert await idle_store.get_by_token_digest(legacy.token_digest)
        clock[0] = legacy.expires_at + timedelta(seconds=1)
        assert await idle_store.get_by_token_digest(legacy.token_digest) is None

    asyncio.run(scenario())


def test_authorization_state_is_restart_safe_and_atomically_single_use() -> None:
    async def scenario() -> None:
        factory = _database()
        created_at = datetime.now(UTC)
        request = AuthorizationRequest(
            state_digest="c" * 64,
            nonce="nonce-value",
            code_verifier="verifier-value",
            created_at=created_at,
            expires_at=created_at + timedelta(minutes=10),
        )
        await SqlAuthorizationRequestStore(factory).put(request)

        restarted_replica = SqlAuthorizationRequestStore(factory)
        consumed = await restarted_replica.consume(request.state_digest)
        assert consumed is not None
        assert consumed.state_digest == request.state_digest
        assert consumed.nonce == request.nonce
        assert consumed.code_verifier == request.code_verifier
        assert (
            await SqlAuthorizationRequestStore(factory).consume(request.state_digest)
            is None
        )

    asyncio.run(scenario())
