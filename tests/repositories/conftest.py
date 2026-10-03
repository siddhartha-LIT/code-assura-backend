from collections.abc import Iterator
from dataclasses import dataclass, field
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.container import ApplicationContainer
from app.core.security import CredentialCipher
from app.crud.memory import (
    InMemoryCredentialStore,
    InMemoryRepositoryStore,
    StaticPipelineDirectory,
)
from app.domain.repositories.models import GitProvider
from app.main import create_app
from app.services.ports import ValidatedRepository
from app.services.repository_service import RepositoryIntegrationService

TEST_KEY = "MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="


@dataclass
class FakeGitProvider:
    """Answers like GitHub/Bitbucket without touching the network."""

    error: Exception | None = None
    calls: list[tuple[GitProvider, str, str, str]] = field(default_factory=list)

    def validate(
        self, provider: GitProvider, repository_url: str, username: str, pat: str
    ) -> ValidatedRepository:
        self.calls.append((provider, repository_url, username, pat))
        if self.error is not None:
            raise self.error
        name = repository_url.rstrip("/").split("/", 3)[-1].removesuffix(".git")
        return ValidatedRepository(
            external_id=f"ext-{name}",
            full_name=name,
            default_branch="main",
            description="from provider",
        )


@dataclass
class Harness:
    client: TestClient
    pipelines: StaticPipelineDirectory
    credentials: InMemoryCredentialStore
    provider: FakeGitProvider

    def new_pipeline(self) -> UUID:
        pipeline_id = uuid4()
        self.pipelines.pipeline_ids.add(pipeline_id)
        return pipeline_id

    def create_credential(self, pipeline_id: UUID, **overrides) -> dict:
        payload = {
            "credential_name": "github-ci-readonly",
            "provider": "github",
            "username": "octocat",
            "pat_token": "test-pat-do-not-return",
            "username_is_secret": True,
            "description": "CI read-only credential",
            **overrides,
        }
        response = self.client.post(
            f"/api/v1/pipelines/{pipeline_id}/repository-credentials", json=payload
        )
        assert response.status_code == 201, response.text
        return response.json()


@pytest.fixture
def harness() -> Iterator[Harness]:
    pipelines = StaticPipelineDirectory()
    credentials = InMemoryCredentialStore()
    provider = FakeGitProvider()
    container = ApplicationContainer(
        repository_integrations=RepositoryIntegrationService(
            pipelines,
            credentials,
            InMemoryRepositoryStore(),
            CredentialCipher(TEST_KEY),
            provider,
        )
    )
    with TestClient(create_app(container)) as client:
        yield Harness(client, pipelines, credentials, provider)
