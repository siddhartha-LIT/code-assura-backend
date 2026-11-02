import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.api.v1.runs import get_pipeline_run_eligibility
from app.auth.models import ActorType, AuthenticatedPrincipal
from app.auth.permissions import Role
from app.core.exceptions import OperationNotReadyError
from app.crud.memory_runner import InMemoryRunnerRegistrationStore
from app.domain.runner_readiness import (
    FULL_CI_CAPABILITIES,
    LOCAL_DOCKER_CAPABILITIES,
    VALIDATION_ONLY_CAPABILITIES,
    RunnerProvider,
    RunnerReadiness,
)
from app.services.execution.actions import ContainerSourceCheckoutAction
from app.services.execution.results import CommandExecutionResult
from app.services.runner_readiness_service import RunnerReadinessService


def service(store, provider="LOCAL_DOCKER"):
    organization_id = uuid4()
    return organization_id, RunnerReadinessService(
        store,
        provider=provider,
        token="worker-secret",
        organization_id=str(organization_id),
        ttl_seconds=30,
    )


def test_authenticated_heartbeat_registers_capabilities_and_enables_readiness():
    organization_id, readiness = service(InMemoryRunnerRegistrationStore())
    with pytest.raises(PermissionError):
        readiness.heartbeat(
            token="wrong",
            worker_id="worker-1",
            capabilities=LOCAL_DOCKER_CAPABILITIES,
            blockers=(),
        )
    readiness.heartbeat(
        token="worker-secret",
        worker_id="worker-1",
        capabilities=LOCAL_DOCKER_CAPABILITIES,
        blockers=(),
    )
    result = readiness.readiness(organization_id)
    assert result.ready
    assert result.provider is RunnerProvider.LOCAL_DOCKER


def test_expired_heartbeat_and_blocker_fail_closed():
    store = InMemoryRunnerRegistrationStore()
    organization_id, readiness = service(store)
    registered = readiness.heartbeat(
        token="worker-secret",
        worker_id="worker-1",
        capabilities=LOCAL_DOCKER_CAPABILITIES,
        blockers=(),
    )
    store.save(replace(registered, expires_at=datetime.now(UTC) - timedelta(seconds=1)))
    with pytest.raises(OperationNotReadyError, match="heartbeat expired"):
        readiness.require_ready(organization_id)


def test_validation_only_does_not_require_registry_publish_capabilities():
    organization_id, readiness = service(InMemoryRunnerRegistrationStore())
    readiness.heartbeat(
        token="worker-secret",
        worker_id="worker-1",
        capabilities=tuple(sorted(VALIDATION_ONLY_CAPABILITIES)),
        blockers=("Authorized ACR build and publish target is not configured",),
    )

    validation = readiness.readiness_for(
        organization_id, VALIDATION_ONLY_CAPABILITIES
    )
    full = readiness.readiness_for(organization_id, FULL_CI_CAPABILITIES)

    assert validation.ready
    assert validation.blockers == ()
    assert not full.ready
    assert "Missing capabilities: BUILD_ARTIFACT, PUBLISH" in full.blockers


def test_provider_selection_has_no_fallback():
    organization_id, readiness = service(InMemoryRunnerRegistrationStore(), "AZURE")
    result = readiness.readiness(organization_id)
    assert not result.ready
    assert result.provider is RunnerProvider.AZURE
    with pytest.raises(OperationNotReadyError):
        readiness.heartbeat(
            token="worker-secret", worker_id="worker-1", capabilities=(), blockers=()
        )


def test_pipeline_eligibility_separates_validation_from_full_ci_registry_gate():
    organization_id = uuid4()
    pipeline = SimpleNamespace(id=uuid4(), project_id=uuid4())
    component = SimpleNamespace(id=uuid4())
    ready = RunnerReadiness(
        provider=RunnerProvider.LOCAL_DOCKER,
        ready=True,
        capabilities=LOCAL_DOCKER_CAPABILITIES,
        blockers=(),
        worker_id="worker-1",
        heartbeat_at=datetime.now(UTC),
        expires_at=datetime.now(UTC) + timedelta(seconds=30),
        checked_at=datetime.now(UTC),
    )
    container = SimpleNamespace(
        runner_readiness=SimpleNamespace(readiness_for=lambda *_args: ready),
        pipeline_components=SimpleNamespace(list=lambda *_args: ((component,), 1)),
        project_delivery=SimpleNamespace(list_registry_bindings=lambda *_args: ()),
    )
    principal = AuthenticatedPrincipal(
        subject="readiness-test",
        issuer="https://tests.orvion.invalid",
        actor_type=ActorType.USER,
        user_id=uuid4(),
        organization_id=organization_id,
        roles=frozenset({Role.DEVOPS_ENGINEER.value}),
    )

    validation = get_pipeline_run_eligibility(
        pipeline, container, principal, "validation_only"
    )
    full = get_pipeline_run_eligibility(
        pipeline, container, principal, "full_ci"
    )

    assert validation.eligible
    assert validation.blockers == []
    assert not full.eligible
    assert full.blockers == [
        "Component has no authorized registry and image repository binding"
    ]


def test_source_checkout_uses_container_commands_without_token_in_argv(tmp_path: Path):
    pipeline_id = uuid4()
    repository_id = uuid4()
    access = SimpleNamespace(
        username="git-user",
        pat_token="scoped-secret",
        repository=SimpleNamespace(
            pipeline_id=pipeline_id,
            repository_url="https://example.invalid/org/repository.git",
        ),
    )

    class Repositories:
        def checkout_access(self, requested):
            assert requested == repository_id
            return access

    class Executor:
        def __init__(self):
            self.commands = []

        async def execute(self, command, workspace, on_output=None):
            self.commands.append(command)
            now = datetime.now(UTC)
            return CommandExecutionResult("", "", 0, now, now)

    executor = Executor()
    action = ContainerSourceCheckoutAction(
        Repositories(), executor, "alpine/git:2.47.2"
    )
    run = SimpleNamespace(
        pipeline_id=pipeline_id,
        repository_id=repository_id,
        source_commit="a" * 40,
    )
    result = asyncio.run(action.execute(None, run, tmp_path))
    assert result.succeeded and len(executor.commands) == 2
    clone, checkout = executor.commands
    assert clone.image == "alpine/git:2.47.2"
    assert clone.argv == (
        "-c",
        "safe.directory=/workspace",
        "clone",
        "--no-checkout",
        "https://example.invalid/org/repository.git",
        ".",
    )
    assert checkout.image == "alpine/git:2.47.2"
    assert checkout.argv == (
        "-c",
        "safe.directory=/workspace",
        "checkout",
        "--detach",
        "a" * 40,
    )
    assert all(
        "scoped-secret" not in value
        for command in (clone, checkout)
        for value in command.argv
    )
