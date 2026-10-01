from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from repository_integration_service.models import RepositoryCredential
from repository_integration_service.providers import ProviderClient, ProviderRepository
from repository_integration_service.security import CredentialCipher


def auth_headers() -> dict[str, str]:
    return {"Authorization": "Bearer test-service-key"}


def test_options_returns_git_provider_values(client: TestClient) -> None:
    response = client.get("/api/v1/options", headers=auth_headers())
    assert response.status_code == 200
    assert response.json() == {"providers": ["github", "bitbucket"]}


def test_credentials_are_encrypted_redacted_and_scoped(
    client: TestClient,
) -> None:
    scope_id = str(uuid4())
    credential_id = "github-ci-readonly"
    response = client.post(
        "/api/v1/credentials",
        headers=auth_headers(),
        json={
            "id": credential_id,
            "scope_id": scope_id,
            "provider": "github",
            "username": "octocat",
            "pat_token": "do-not-return-this-token",
            "username_is_secret": True,
            "description": "Build account",
        },
    )
    assert response.status_code == 201
    body = response.json()
    assert body["id"] == credential_id
    assert body["scope_id"] == scope_id
    assert body["username_is_secret"] is True
    assert "pat_token" not in body
    assert "username" not in body

    with Session(client.app.state.test_engine) as session:
        stored = session.get(RepositoryCredential, body["id"])
        assert stored is not None
        assert stored.encrypted_pat_token != "do-not-return-this-token"
        assert stored.username_value != "octocat"
        cipher = CredentialCipher("MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=")
        assert cipher.decrypt(stored.encrypted_pat_token) == "do-not-return-this-token"
        assert cipher.decrypt(stored.username_value) == "octocat"

    other_scope = client.get(
        f"/api/v1/scopes/{uuid4()}/credentials", headers=auth_headers()
    )
    assert other_scope.status_code == 200
    assert other_scope.json()["total"] == 0


def test_repository_link_validates_credential_provider_and_saves_provider_data(
    client: TestClient, monkeypatch
) -> None:
    scope_id = str(uuid4())
    credential_id = "repo-integration-primary"
    client.post(
        "/api/v1/credentials",
        headers=auth_headers(),
        json={
            "id": credential_id,
            "scope_id": scope_id,
            "provider": "github",
            "username": "octocat",
            "pat_token": "PAT",
            "username_is_secret": False,
            "description": "read only",
        },
    ).json()
    observed: list[tuple[str, str, str]] = []

    def validate(self, provider, repository_url, username, pat_token):
        observed.append((provider.value, repository_url, pat_token))
        assert username == "octocat"
        return ProviderRepository("42", "octocat/widgets", "main", "Widgets")

    monkeypatch.setattr(ProviderClient, "validate", validate)
    response = client.post(
        "/api/v1/repositories",
        headers=auth_headers(),
        json={
            "scope_id": scope_id,
            "provider": "github",
            "credential_id": credential_id,
            "repository_url": "https://github.com/octocat/widgets",
        },
    )
    assert response.status_code == 201
    assert response.json()["full_name"] == "octocat/widgets"
    assert response.json()["external_id"] == "42"
    assert response.json()["credential_id"] == credential_id
    assert observed == [("github", "https://github.com/octocat/widgets", "PAT")]
    assert "PAT" not in response.text


def test_missing_auth_and_out_of_scope_credential_are_rejected(
    client: TestClient,
) -> None:
    no_auth = client.get(f"/api/v1/scopes/{uuid4()}/repositories")
    assert no_auth.status_code == 401

    credential_id = "scope-mismatch-credential"
    client.post(
        "/api/v1/credentials",
        headers=auth_headers(),
        json={
            "id": credential_id,
            "scope_id": str(uuid4()),
            "provider": "github",
            "username": "octocat",
            "pat_token": "PAT",
            "username_is_secret": False,
        },
    ).json()
    response = client.post(
        "/api/v1/repositories",
        headers=auth_headers(),
        json={
            "scope_id": str(uuid4()),
            "provider": "github",
            "credential_id": credential_id,
            "repository_url": "https://github.com/octocat/widgets",
        },
    )
    assert response.status_code == 404


def test_duplicate_caller_credential_id_conflicts(client: TestClient) -> None:
    credential_id = "duplicate-credential-name"
    payload = {
        "id": credential_id,
        "scope_id": str(uuid4()),
        "provider": "github",
        "username": "octocat",
        "pat_token": "PAT",
        "username_is_secret": False,
    }
    first = client.post("/api/v1/credentials", headers=auth_headers(), json=payload)
    second = client.post(
        "/api/v1/credentials",
        headers=auth_headers(),
        json={**payload, "scope_id": str(uuid4())},
    )
    assert first.status_code == 201
    assert second.status_code == 409


def test_non_provider_url_is_rejected_before_http_call(monkeypatch) -> None:
    from repository_integration_service.models import GitProvider
    from repository_integration_service.providers import InvalidRepositoryAccess

    def unexpected_request(*args, **kwargs):
        raise AssertionError("provider request must not be sent for untrusted URL")

    monkeypatch.setattr(
        "repository_integration_service.providers.httpx.get", unexpected_request
    )
    import pytest

    with pytest.raises(InvalidRepositoryAccess):
        ProviderClient().validate(
            GitProvider.GITHUB,
            "https://127.0.0.1/private/repo",
            "user",
            "token",
        )
