from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from app.auth.dependencies import get_authenticated_principal
from app.auth.models import ActorType, AuthenticatedPrincipal
from app.auth.permissions import Role
from app.auth.sessions import SessionRecord, digest_session_token


def _principal(role: Role, organization_id: UUID) -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        subject=f"{role.value}-{organization_id}",
        issuer="https://tests.orvion.invalid",
        actor_type=ActorType.USER,
        user_id=uuid4(),
        organization_id=organization_id,
        roles=frozenset({role.value}),
    )


def _authenticate(harness, principal: AuthenticatedPrincipal) -> None:
    harness.client.app.dependency_overrides[get_authenticated_principal] = (
        lambda: principal
    )


def test_project_create_list_and_detail_are_tenant_scoped(harness) -> None:
    organization_a, organization_b = uuid4(), uuid4()
    owner_a = _principal(Role.ORGANIZATION_OWNER, organization_a)
    owner_b = _principal(Role.ORGANIZATION_OWNER, organization_b)

    _authenticate(harness, owner_a)
    project_a = harness.client.post(
        "/api/v1/projects", json={"name": "Shared name"}
    )
    assert project_a.status_code == 201

    _authenticate(harness, owner_b)
    project_b = harness.client.post(
        "/api/v1/projects", json={"name": "Shared name"}
    )
    assert project_b.status_code == 201
    page = harness.client.get("/api/v1/projects")
    assert page.status_code == 200
    assert [item["id"] for item in page.json()["items"]] == [
        project_b.json()["id"]
    ]
    assert (
        harness.client.get(
            f"/api/v1/projects/{project_a.json()['id']}"
        ).status_code
        == 404
    )

    _authenticate(harness, owner_a)
    assert (
        harness.client.get(
            f"/api/v1/projects/{project_a.json()['id']}"
        ).status_code
        == 200
    )


def test_project_roles_are_deny_by_default(harness) -> None:
    organization_id = uuid4()
    developer = _principal(Role.DEVELOPER, organization_id)
    _authenticate(harness, developer)
    assert harness.client.get("/api/v1/projects").status_code == 200
    assert (
        harness.client.post(
            "/api/v1/projects", json={"name": "Denied write"}
        ).status_code
        == 403
    )

    platform_admin = _principal(Role.PLATFORM_ADMIN, organization_id)
    _authenticate(harness, platform_admin)
    assert harness.client.get("/api/v1/projects").status_code == 403


def test_principal_without_active_tenant_membership_is_forbidden(harness) -> None:
    principal = AuthenticatedPrincipal(
        subject="unbound-user",
        issuer="https://tests.orvion.invalid",
        actor_type=ActorType.USER,
        user_id=uuid4(),
        roles=frozenset({Role.ORGANIZATION_OWNER.value}),
    )
    _authenticate(harness, principal)
    assert harness.client.get("/api/v1/projects").status_code == 403


def test_legacy_unowned_project_is_not_visible(harness) -> None:
    legacy = harness.container.projects.create("Legacy unowned")
    _authenticate(harness, _principal(Role.ORGANIZATION_OWNER, uuid4()))

    page = harness.client.get("/api/v1/projects")
    assert page.status_code == 200
    assert all(item["id"] != str(legacy.id) for item in page.json()["items"])
    assert harness.client.get(f"/api/v1/projects/{legacy.id}").status_code == 404


class _SessionStore:
    def __init__(self, record: SessionRecord | None) -> None:
        self.record = record

    async def get_by_token_digest(self, token_digest: str) -> SessionRecord | None:
        if self.record is None or self.record.token_digest != token_digest:
            return None
        return self.record


def test_missing_invalid_and_revoked_sessions_are_unauthenticated(harness) -> None:
    harness.client.app.dependency_overrides.pop(get_authenticated_principal)
    assert harness.client.get("/api/v1/projects").status_code == 401

    harness.client.app.state.auth_sessions = _SessionStore(None)
    assert (
        harness.client.get(
            "/api/v1/projects",
            headers={"Cookie": "__Host-orvion_session=invalid"},
        ).status_code
        == 401
    )

    token = "revoked-session-token"
    now = datetime.now(UTC)
    revoked = SessionRecord(
        id=uuid4(),
        token_digest=digest_session_token(token),
        principal=_principal(Role.ORGANIZATION_OWNER, uuid4()),
        csrf_digest="unused",
        created_at=now - timedelta(minutes=1),
        expires_at=now + timedelta(hours=1),
        revoked_at=now,
    )
    harness.client.app.state.auth_sessions = _SessionStore(revoked)
    assert (
        harness.client.get(
            "/api/v1/projects",
            headers={"Cookie": f"__Host-orvion_session={token}"},
        ).status_code
        == 401
    )


def test_tenant_ownership_is_not_accepted_from_request(harness) -> None:
    organization_id = uuid4()
    _authenticate(harness, _principal(Role.ORGANIZATION_OWNER, organization_id))
    rejected = harness.client.post(
        "/api/v1/projects",
        json={"name": "Server owned", "organization_id": str(uuid4())},
    )
    assert rejected.status_code == 422
    response = harness.client.post(
        "/api/v1/projects", json={"name": "Server owned"}
    )
    assert response.status_code == 201
    project = harness.container.projects.get(UUID(response.json()["id"]))
    assert project.organization_id == organization_id
