from uuid import uuid4

import httpx
import pytest

from app.core.exceptions import GitProviderUnavailableError
from app.crud.memory import InMemoryPipelineRepository
from app.domain.pipelines.models import Pipeline
from app.domain.repositories.models import GitProvider
from app.services.integrations.git_providers import (
    HttpGitProviderValidator,
)
from app.services.repository_service import PipelineDirectory


def client_answering(handler, calls: list[str] | None = None) -> httpx.Client:
    def transport(request: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(request.url.path)
        return handler(request)

    return httpx.Client(transport=httpx.MockTransport(transport))


def test_pipeline_directory_reads_the_pipeline_store() -> None:
    pipelines = InMemoryPipelineRepository()
    pipeline = Pipeline(project_id=uuid4(), name="build")
    pipelines.add(pipeline)
    directory = PipelineDirectory(pipelines)

    assert directory.exists(pipeline.id) is True
    assert directory.exists(uuid4()) is False


@pytest.mark.parametrize(
    "url",
    [
        "http://github.com/a/b",
        "https://gitlab.com/a/b",
        "https://user:pw@github.com/a/b",
        "https://github.com/a",
        "https://github.com/a/b/c",
        "https://github.com/a/b?x=1",
        "https://github.com/../b",
    ],
)
def test_malformed_repository_urls_are_rejected_without_network(url) -> None:
    def fail(_request: httpx.Request) -> httpx.Response:
        raise AssertionError("must not call the provider")

    validator = HttpGitProviderValidator(
        httpx.Client(transport=httpx.MockTransport(fail))
    )
    with pytest.raises(ValueError):
        validator.validate(GitProvider.GITHUB, url, "user", "pat")


def test_github_repository_metadata_is_returned() -> None:
    def github(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/repos/lohiya/api"
        assert request.headers["Authorization"] == "Bearer pat"
        return httpx.Response(
            200,
            json={
                "id": 42,
                "full_name": "lohiya/api",
                "default_branch": "main",
                "description": None,
            },
        )

    validator = HttpGitProviderValidator(
        httpx.Client(transport=httpx.MockTransport(github))
    )
    result = validator.validate(
        GitProvider.GITHUB, "https://github.com/lohiya/api.git", "user", "pat"
    )
    assert (result.external_id, result.full_name, result.default_branch) == (
        "42",
        "lohiya/api",
        "main",
    )


@pytest.mark.parametrize(
    ("status", "error"),
    [(401, ValueError), (404, ValueError), (429, GitProviderUnavailableError)],
)
def test_provider_status_codes_are_mapped(status, error) -> None:
    validator = HttpGitProviderValidator(
        httpx.Client(transport=httpx.MockTransport(lambda _r: httpx.Response(status)))
    )
    with pytest.raises(error):
        validator.validate(GitProvider.GITHUB, "https://github.com/a/b", "u", "p")
