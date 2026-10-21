import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.core.exceptions import OperationNotReadyError, UpstreamUnavailableError
from app.domain.common.errors import DomainValidationError
from app.domain.integrations.azure import (
    AzureAuthenticationMethod,
    AzureConnectionStatus,
)
from app.domain.isolated_runner import (
    ArtifactReference,
    IsolatedJobRequest,
    IsolatedJobResult,
    IsolatedJobState,
    RunnerCapability,
    RunnerLimits,
)
from app.services.runners.artifacts import VerifiedArtifactStore
from app.services.runners.azure import (
    AzureAcrTasksAdapter,
    AzureIsolatedRunnerAdapter,
    AzureRunnerBinding,
    ProviderBackedRunner,
)
from app.services.runners.ports import RunnerProviderRegistry


class Connections:
    def __init__(self, connection) -> None:
        self.connection = connection

    def get(self, organization_id, connection_id):
        if (
            organization_id != self.connection.organization_id
            or connection_id != self.connection.id
        ):
            from app.core.exceptions import EntityNotFoundError

            raise EntityNotFoundError("Azure connection", connection_id)
        return self.connection


class Transport:
    def __init__(self) -> None:
        self.payloads = []
        self.cancelled = False
        self.cleaned = False
        self.states = [IsolatedJobState.RUNNING, IsolatedJobState.SUCCEEDED]

    async def submit_container_apps_job(self, _binding, payload):
        self.payloads.append(payload)
        return "aca-execution-1"

    async def submit_acr_task(self, _binding, payload):
        self.payloads.append(payload)
        return "acr-task-1"

    async def status(self, _binding, _external_id):
        return IsolatedJobResult(self.states.pop(0))

    async def cancel(self, _binding, _external_id):
        self.cancelled = True

    async def logs(self, _binding, _external_id, _cursor):
        return "safe log", None

    async def cleanup(self, _binding, _external_id):
        self.cleaned = True


class Blob:
    def __init__(self, corrupt=False) -> None:
        self.items = {}
        self.corrupt = corrupt

    async def put(self, name, content):
        self.items[name] = content

    async def exists(self, name):
        return name in self.items

    async def get(self, name):
        return b"corrupt" if self.corrupt else self.items[name]


def _request(organization_id, capability=RunnerCapability.TEST):
    return IsolatedJobRequest(
        organization_id=organization_id,
        project_id=uuid4(),
        pipeline_id=uuid4(),
        run_id=uuid4(),
        configuration_version_id=uuid4(),
        source_commit="a" * 40,
        action_id="unit-tests",
        action_definition_sha256="b" * 64,
        capabilities=frozenset({capability}),
        limits=RunnerLimits(1000, 1024, 600),
        lease_fence=2,
        idempotency_key="run:action:2",
        scoped_credential_references=("github-read-token",),
    )


def _adapter(method=AzureAuthenticationMethod.WORKLOAD_IDENTITY):
    organization_id, connection_id = uuid4(), uuid4()
    connection = SimpleNamespace(
        id=connection_id,
        organization_id=organization_id,
        status=AzureConnectionStatus.CONNECTED,
        authentication_method=method,
    )
    binding = AzureRunnerBinding(
        organization_id,
        connection_id,
        "subscription",
        container_apps_job_resource_id="/subscriptions/s/jobs/runner",
        acr_registry_resource_id="/subscriptions/s/registries/acr",
        workload_identity_client_id=str(uuid4()),
        approved_resource_ids=frozenset(
            {
                "/subscriptions/s/jobs/runner",
                "/subscriptions/s/registries/acr",
            }
        ),
    )
    transport = Transport()
    return AzureIsolatedRunnerAdapter(
        Connections(connection), binding, transport
    ), transport


def test_contract_rejects_secret_values_and_invalid_digests() -> None:
    with pytest.raises(DomainValidationError):
        ArtifactReference("azure-blob://x", "not-a-digest")
    request = _request(uuid4())
    with pytest.raises(DomainValidationError, match="names, not values"):
        IsolatedJobRequest(
            **{
                name: getattr(request, name)
                for name in request.__dataclass_fields__
                if name != "scoped_credential_references"
            },
            scoped_credential_references=("TOKEN=secret",),
        )


def test_azure_adapter_enforces_organization_identity_and_capabilities() -> None:
    adapter, _ = _adapter()
    with pytest.raises(OperationNotReadyError, match="organization"):
        asyncio.run(adapter.submit(_request(uuid4())))
    cli_adapter, _ = _adapter(AzureAuthenticationMethod.AZURE_CLI)
    request = _request(cli_adapter._binding.organization_id)
    with pytest.raises(OperationNotReadyError, match="Azure CLI"):
        asyncio.run(cli_adapter.submit(request))


def test_submission_idempotency_status_and_cleanup_are_mock_verified() -> None:
    adapter, transport = _adapter()
    request = _request(adapter._binding.organization_id)
    runner = ProviderBackedRunner(
        lambda _job: request, RunnerProviderRegistry(adapter), poll_seconds=0.001
    )
    asyncio.run(runner.execute(request))
    assert transport.payloads[0]["idempotency_key"] == request.idempotency_key
    assert "secret" not in repr(transport.payloads[0]).lower()
    assert transport.cleaned
    first = asyncio.run(adapter.submit(request))
    duplicate = asyncio.run(adapter.submit(request))
    assert first.external_id == duplicate.external_id
    assert transport.payloads[-1]["idempotency_key"] == request.idempotency_key


def test_cancellation_reaches_provider_and_no_fallback_is_selected() -> None:
    async def scenario() -> None:
        adapter, transport = _adapter()
        transport.states = [IsolatedJobState.RUNNING] * 100
        request = _request(adapter._binding.organization_id)
        runner = ProviderBackedRunner(
            lambda _job: request, RunnerProviderRegistry(adapter), poll_seconds=0.001
        )
        task = asyncio.create_task(runner.execute(request))
        await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert transport.cancelled and transport.cleaned

    asyncio.run(scenario())
    with pytest.raises(OperationNotReadyError):
        RunnerProviderRegistry().select(_request(uuid4()))


def test_provider_timeout_fails_the_job_and_still_cleans_up() -> None:
    adapter, transport = _adapter()
    transport.states = [IsolatedJobState.TIMED_OUT]
    request = _request(adapter._binding.organization_id)
    runner = ProviderBackedRunner(
        lambda _job: request, RunnerProviderRegistry(adapter), poll_seconds=0.001
    )

    with pytest.raises(UpstreamUnavailableError, match="timed_out"):
        asyncio.run(runner.execute(request))

    assert transport.cleaned


def test_acr_build_requires_explicit_capability_and_verified_contract() -> None:
    adapter, transport = _adapter()
    acr = AzureAcrTasksAdapter(adapter._connections, adapter._binding, transport)
    request = _request(adapter._binding.organization_id, RunnerCapability.IMAGE_BUILD)
    handle = asyncio.run(acr.submit(request))
    assert handle.provider == "azure_acr_tasks"
    assert transport.payloads[0]["source_commit"] == "a" * 40


def test_missing_workload_identity_and_azure_failure_fail_closed() -> None:
    adapter, _ = _adapter()
    adapter._binding = AzureRunnerBinding(  # type: ignore[misc]
        adapter._binding.organization_id,
        adapter._binding.connection_id,
        "subscription",
        container_apps_job_resource_id="/subscriptions/s/jobs/runner",
        approved_resource_ids=frozenset({"/subscriptions/s/jobs/runner"}),
    )
    with pytest.raises(OperationNotReadyError, match="workload identity"):
        asyncio.run(adapter.submit(_request(adapter._binding.organization_id)))

    class FailingTransport(Transport):
        async def submit_container_apps_job(self, _binding, _payload):
            raise UpstreamUnavailableError("Azure API unavailable")

    healthy, _ = _adapter()
    failing = AzureIsolatedRunnerAdapter(
        healthy._connections, healthy._binding, FailingTransport()
    )
    with pytest.raises(UpstreamUnavailableError, match="Azure API"):
        asyncio.run(failing.submit(_request(failing._binding.organization_id)))


def test_artifact_is_durable_only_after_round_trip_integrity_verification() -> None:
    good = asyncio.run(
        VerifiedArtifactStore(Blob()).persist(uuid4(), uuid4(), "report.json", b"ok")
    )
    assert len(good.sha256) == 64
    with pytest.raises(UpstreamUnavailableError, match="integrity"):
        asyncio.run(
            VerifiedArtifactStore(Blob(corrupt=True)).persist(
                uuid4(), uuid4(), "report.json", b"ok"
            )
        )
    with pytest.raises(OperationNotReadyError, match="not configured"):
        asyncio.run(VerifiedArtifactStore(None).persist(uuid4(), uuid4(), "x", b"x"))
