from collections.abc import Iterator
from dataclasses import dataclass, field
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from app.auth.dependencies import get_authenticated_principal
from app.auth.models import ActorType, AuthenticatedPrincipal
from app.auth.permissions import Role
from app.core.container import ApplicationContainer
from app.core.security import CredentialCipher
from app.crud.memory import (
    InMemoryCredentialStore,
    InMemoryPipelineRepository,
    InMemoryPipelineTriggerRepository,
    InMemoryProjectRepository,
    InMemoryRepositoryStore,
)
from app.domain.repositories.models import GitProvider, Repository
from app.main import create_app
from app.services import PipelineService, ProjectService
from app.services.ports import ValidatedRepository
from app.services.repository_service import (
    PipelineDirectory,
    RepositoryIntegrationService,
)
from app.services.trigger_service import PipelineTriggerService

TEST_KEY = "MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="
TEST_ORGANIZATION_ID = UUID("00000000-0000-0000-0000-000000000301")


@dataclass
class FakeGitProvider:
    """Answers like GitHub/Bitbucket without touching the network."""

    error: Exception | None = None
    calls: list[tuple[GitProvider, str, str, str]] = field(default_factory=list)
    branches: tuple[str, ...] = ("main", "release/1.0")
    branch_calls: list[tuple[Repository, str, str]] = field(default_factory=list)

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

    def list_branches(
        self, repository: Repository, username: str, pat_token: str
    ) -> tuple[str, ...]:
        self.branch_calls.append((repository, username, pat_token))
        if self.error is not None:
            raise self.error
        return self.branches


@dataclass
class Harness:
    client: TestClient
    projects: ProjectService
    pipelines: PipelineService
    credentials: InMemoryCredentialStore
    provider: FakeGitProvider
    repositories: InMemoryRepositoryStore
    triggers: InMemoryPipelineTriggerRepository
    cipher: CredentialCipher

    def new_pipeline(self) -> UUID:
        project = self.projects.create_for_organization(
            TEST_ORGANIZATION_ID, f"Repository project {uuid4()}"
        )
        return self.pipelines.create(
            project.id, f"Repository pipeline {uuid4()}"
        ).id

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
    project_store = InMemoryProjectRepository()
    pipeline_store = InMemoryPipelineRepository()
    projects = ProjectService(project_store)
    pipelines = PipelineService(pipeline_store, project_store)
    pipeline_directory = PipelineDirectory(pipeline_store)
    credentials = InMemoryCredentialStore()
    repositories = InMemoryRepositoryStore()
    triggers = InMemoryPipelineTriggerRepository()
    provider = FakeGitProvider()
    cipher = CredentialCipher(TEST_KEY)
    repository_integrations = RepositoryIntegrationService(
        pipeline_directory,
        credentials,
        repositories,
        cipher,
        provider,
    )
    container = ApplicationContainer(
        projects=projects,
        pipelines=pipelines,
        repository_integrations=repository_integrations,
        pipeline_triggers=PipelineTriggerService(
            pipeline_directory,
            repositories,
            triggers,
            repository_integrations,
            cipher,
        ),
    )
    app = create_app(container)
    app.dependency_overrides[get_authenticated_principal] = lambda: (
        AuthenticatedPrincipal(
            subject="repository-owner",
            issuer="https://tests.orvion.invalid",
            actor_type=ActorType.USER,
            user_id=UUID("00000000-0000-0000-0000-000000000302"),
            organization_id=TEST_ORGANIZATION_ID,
            roles=frozenset({Role.ORGANIZATION_OWNER.value}),
        )
    )
    with TestClient(app) as client:
        yield Harness(
            client,
            projects,
            pipelines,
            credentials,
            provider,
            repositories,
            triggers,
            cipher,
        )
