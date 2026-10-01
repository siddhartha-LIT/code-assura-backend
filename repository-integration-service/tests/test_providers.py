import httpx
import pytest

from repository_integration_service.models import GitProvider
from repository_integration_service.providers import (
    InvalidRepositoryAccess,
    ProviderClient,
)


class MockResponse:
    def __init__(self, status_code: int, data: dict) -> None:
        self.status_code = status_code
        self._data = data

    def json(self) -> dict:
        return self._data


def test_github_validation_uses_bearer_pat_and_maps_repository(monkeypatch) -> None:
    calls: list[tuple[str, dict]] = []

    def fake_get(url: str, **kwargs):
        calls.append((url, kwargs))
        return MockResponse(
            200,
            {
                "id": 123,
                "full_name": "team/service",
                "default_branch": "main",
                "description": "Service repository",
            },
        )

    monkeypatch.setattr(httpx, "get", fake_get)
    repo = ProviderClient().validate(
        GitProvider.GITHUB,
        "https://github.com/team/service.git",
        "account",
        "github-pat",
    )

    assert calls[0][0] == "https://api.github.com/repos/team/service"
    assert calls[0][1]["headers"]["Authorization"] == "Bearer github-pat"
    assert calls[0][1]["follow_redirects"] is False
    assert repo.external_id == "123"
    assert repo.default_branch == "main"


def test_bitbucket_validation_uses_basic_auth_and_maps_main_branch(monkeypatch) -> None:
    calls: list[tuple[str, dict]] = []

    def fake_get(url: str, **kwargs):
        calls.append((url, kwargs))
        return MockResponse(
            200,
            {
                "uuid": "{bb-123}",
                "full_name": "workspace/service",
                "mainbranch": {"name": "develop"},
                "description": "Service repository",
            },
        )

    monkeypatch.setattr(httpx, "get", fake_get)
    repo = ProviderClient().validate(
        GitProvider.BITBUCKET,
        "https://bitbucket.org/workspace/service",
        "account-name",
        "bitbucket-token",
    )

    assert calls[0][0] == "https://api.bitbucket.org/2.0/repositories/workspace/service"
    assert calls[0][1]["auth"] is not None
    assert calls[0][1]["follow_redirects"] is False
    assert repo.external_id == "{bb-123}"
    assert repo.default_branch == "develop"


def test_unauthorized_provider_response_is_safe(monkeypatch) -> None:
    def fake_get(url: str, **kwargs):
        return MockResponse(401, {"message": "token should not be returned"})

    monkeypatch.setattr(httpx, "get", fake_get)
    with pytest.raises(InvalidRepositoryAccess, match="Credential is invalid"):
        ProviderClient().validate(
            GitProvider.GITHUB,
            "https://github.com/team/service",
            "account",
            "secret-token",
        )
