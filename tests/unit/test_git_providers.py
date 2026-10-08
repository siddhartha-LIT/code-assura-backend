import base64
from uuid import uuid4

import httpx
import pytest

from app.core.exceptions import GitProviderUnavailableError
from app.crud.memory import InMemoryPipelineRepository
from app.domain.pipelines.models import Pipeline
from app.domain.repositories.models import GitProvider, Repository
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
    ("provider", "first_response", "second_response", "expected_paths"),
    [
        (
            GitProvider.GITHUB,
            [{"name": "main"}],
            [{"name": "release/1.0"}],
            [
                "/repos/lohiya/api/branches",
                "/repos/lohiya/api/branches",
            ],
        ),
        (
            GitProvider.BITBUCKET,
            {"values": [{"name": "main"}], "next": "https://api.bitbucket.org/page/2"},
            {"values": [{"name": "release/1.0"}], "next": None},
            [
                "/2.0/repositories/lohiya/api/refs/branches",
                "/page/2",
            ],
        ),
    ],
)
def test_repository_branches_are_paginated(
    provider, first_response, second_response, expected_paths
) -> None:
    calls: list[httpx.Request] = []

    def git_host(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            headers = (
                {
                    "Link": (
                        '<https://api.github.com/repos/lohiya/api/branches?page=2>'
                        '; rel="next"'
                    )
                }
                if provider is GitProvider.GITHUB
                else {}
            )
            return httpx.Response(200, json=first_response, headers=headers)
        return httpx.Response(200, json=second_response)

    validator = HttpGitProviderValidator(
        httpx.Client(transport=httpx.MockTransport(git_host))
    )
    repository = Repository(
        pipeline_id=uuid4(),
        provider=provider,
        external_id="repo-id",
        full_name="lohiya/api",
        default_branch="main",
        repository_url=f"https://{provider.value}.com/lohiya/api",
        credential_id=uuid4(),
    )

    branches = validator.list_branches(repository, "user", "pat")

    assert branches == ("main", "release/1.0")
    assert [request.url.path for request in calls] == expected_paths
    if provider is GitProvider.GITHUB:
        assert calls[0].headers["Authorization"] == "Bearer pat"
    else:
        assert calls[0].headers["Authorization"].startswith("Basic ")


@pytest.mark.parametrize(
    ("status", "headers", "error", "message"),
    [
        (
            403,
            {},
            ValueError,
            "Contents: Read permission",
        ),
        (
            403,
            {"X-RateLimit-Remaining": "0"},
            GitProviderUnavailableError,
            "rate limit",
        ),
        (401, {}, ValueError, "rejected the saved credentials"),
    ],
)
def test_github_branch_lookup_reports_authentication_and_permission_errors(
    status, headers, error, message
) -> None:
    validator = HttpGitProviderValidator(
        httpx.Client(
            transport=httpx.MockTransport(
                lambda _request: httpx.Response(status, headers=headers)
            )
        )
    )
    repository = Repository(
        pipeline_id=uuid4(),
        provider=GitProvider.GITHUB,
        external_id="repo-id",
        full_name="lohiya/api",
        default_branch="main",
        repository_url="https://github.com/lohiya/api",
        credential_id=uuid4(),
    )

    with pytest.raises(error, match=message):
        validator.list_branches(repository, "user", "pat")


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


def test_github_branch_sha_and_pipeline_file_are_resolved_at_exact_commit() -> None:
    calls: list[httpx.Request] = []
    source = "version: 1\ngroups: []\n"

    def github(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if "/branches/" in request.url.path:
            return httpx.Response(200, json={"commit": {"sha": "a" * 40}})
        return httpx.Response(
            200,
            json={
                "encoding": "base64",
                "content": base64.b64encode(source.encode()).decode(),
            },
        )

    validator = HttpGitProviderValidator(
        httpx.Client(transport=httpx.MockTransport(github))
    )
    repository = Repository(
        pipeline_id=uuid4(),
        provider=GitProvider.GITHUB,
        external_id="repo-id",
        full_name="lohiya/api",
        default_branch="main",
        repository_url="https://github.com/lohiya/api",
        credential_id=uuid4(),
    )

    sha = validator.resolve_branch(repository, "feature/test", "user", "pat")
    result = validator.read_file(repository, "pipeline.yaml", sha, "user", "pat")

    assert sha == "a" * 40
    assert result == source
    assert calls[1].url.params["ref"] == sha
    assert all(request.headers["Authorization"] == "Bearer pat" for request in calls)
