import json
from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.auth.models import ActorType, AuthenticatedPrincipal
from app.auth.permissions import Role
from app.auth.sessions import SessionRecord, digest_csrf_token, digest_session_token
from app.core.config import settings
from app.core.container import ApplicationContainer
from app.core.exceptions import EntityNotFoundError, OperationNotReadyError
from app.crud.memory_execution import InMemoryExecutionQueueStore
from app.crud.memory_release import InMemoryReleaseStore
from app.domain.execution_jobs import ExecutionJobStatus
from app.domain.runs.status import ExecutionStatus
from app.main import create_app
from app.services.execution.local_process import _safe_process_environment
from app.services.execution_queue_service import ExecutionQueueService
from app.services.release_service import ReleaseService


def test_execution_queue_is_idempotent_and_enforces_tenant_capacity() -> None:
    store = InMemoryExecutionQueueStore()
    service = ExecutionQueueService(store, per_tenant_limit=1)
    organization_a, organization_b = uuid4(), uuid4()
    run_a1, run_a2, run_b = uuid4(), uuid4(), uuid4()
    first = service.enqueue(organization_a, run_a1)
    assert service.enqueue(organization_a, run_a1).id == first.id
    service.enqueue(organization_a, run_a2)
    service.enqueue(organization_b, run_b)

    claimed_a = service.claim("worker-a")
    claimed_b = service.claim("worker-b")
    assert claimed_a and claimed_a.organization_id == organization_a
    assert claimed_b and claimed_b.organization_id == organization_b
    assert service.claim("worker-c") is None


def test_execution_queue_recovers_expired_lease_and_bounds_retries() -> None:
    store = InMemoryExecutionQueueStore()
    service = ExecutionQueueService(
        store,
        lease_seconds=30,
        max_attempts=2,
        retry_delay_seconds=1,
    )
    organization_id = uuid4()
    service.enqueue(organization_id, uuid4())
    first = service.claim("worker-a")
    assert first and first.status is ExecutionJobStatus.LEASED
    store._jobs[first.id] = replace(
        first, lease_expires_at=datetime.now(UTC) - timedelta(seconds=1)
    )
    assert service.recover_expired() == 1
    second = service.claim("worker-b")
    assert second and second.attempt == 2
    failed = service.fail(second.id, "worker-b", second.attempt, "sanitized failure")
    assert failed.status is ExecutionJobStatus.FAILED
    assert failed.last_error == "sanitized failure"


def test_execution_failure_is_scheduled_for_a_bounded_retry() -> None:
    service = ExecutionQueueService(
        InMemoryExecutionQueueStore(), max_attempts=2, retry_delay_seconds=1
    )
    service.enqueue(uuid4(), uuid4())
    claimed = service.claim("worker-a")
    assert claimed
    retry = service.fail(
        claimed.id, "worker-a", claimed.attempt, "temporary failure"
    )
    assert retry.status is ExecutionJobStatus.RETRY_WAIT
    assert retry.attempt == 1


def test_execution_cancellation_is_idempotent_before_claim() -> None:
    service = ExecutionQueueService(InMemoryExecutionQueueStore())
    organization_id = uuid4()
    queued = service.enqueue(organization_id, uuid4())
    cancelled = service.cancel(organization_id, queued.id)
    assert cancelled.status is ExecutionJobStatus.CANCELLED
    assert service.cancel(organization_id, queued.id) == cancelled


def test_execution_cancellation_during_lease_cannot_finish_as_success() -> None:
    service = ExecutionQueueService(InMemoryExecutionQueueStore())
    organization_id = uuid4()
    queued = service.enqueue(organization_id, uuid4())
    leased = service.claim("worker-a")
    assert leased and leased.id == queued.id
    requested = service.cancel(organization_id, leased.id)
    assert requested.status is ExecutionJobStatus.CANCEL_REQUESTED
    completed = service.complete(leased.id, "worker-a", leased.attempt)
    assert completed.status is ExecutionJobStatus.CANCELLED


def test_repository_commands_do_not_inherit_platform_credentials(monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://platform-secret")
    monkeypatch.setenv("AZURE_CLIENT_SECRET", "cloud-secret")
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", "encryption-secret")
    monkeypatch.setenv("PATH", "safe-path")
    environment = _safe_process_environment()
    assert environment["PATH"] == "safe-path"
    assert "DATABASE_URL" not in environment
    assert "AZURE_CLIENT_SECRET" not in environment
    assert "CREDENTIAL_ENCRYPTION_KEY" not in environment
    template = (
        Path(__file__).parents[2] / "app" / "templates" / "python-pipeline.yaml"
    ).read_text(encoding="utf-8")
    assert "workspace_env.DATABASE_URL" not in template


class _Projects:
    def __init__(self, organization_id, project_id):
        self.organization_id = organization_id
        self.project_id = project_id

    def get_for_organization(self, project_id, organization_id):
        if project_id != self.project_id or organization_id != self.organization_id:
            raise EntityNotFoundError("project", project_id)
        return SimpleNamespace(id=project_id)


class _Artifacts:
    def __init__(self, artifacts=(), documents=None):
        self._artifacts = artifacts
        self._documents = documents or {}

    def list(self, _run_id):
        return self._artifacts

    def read_text(self, _run_id, artifact_id):
        artifact = next(item for item in self._artifacts if item.id == artifact_id)
        return artifact, self._documents[artifact_id]


class _Deployments:
    def __init__(self, organization_id, pipeline_id):
        self.target = SimpleNamespace(
            id=uuid4(),
            organization_id=organization_id,
            pipeline_id=pipeline_id,
            azure_connection_id=uuid4(),
            acr_resource_id="/subscriptions/sub/resourceGroups/rg/providers/Microsoft.ContainerRegistry/registries/acr",
        )

    def get_target(self, organization_id, pipeline_id, target_id):
        if (
            organization_id != self.target.organization_id
            or pipeline_id != self.target.pipeline_id
            or target_id != self.target.id
        ):
            raise EntityNotFoundError("deployment target", target_id)
        return self.target

    def list_configurations(self, _organization_id, _pipeline_id):
        return ()


def _release_service(
    status=ExecutionStatus.PASSED,
    digest: bool | str = True,
    *,
    artifacts=None,
):
    organization_id, project_id, pipeline_id, run_id = (
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
    )
    repository_id, config_id = uuid4(), uuid4()
    image = (
        digest
        if isinstance(digest, str)
        else f"example.azurecr.io/api@sha256:{'a' * 64}"
        if digest
        else ""
    )
    run = SimpleNamespace(
        id=run_id,
        pipeline_id=pipeline_id,
        config_version=SimpleNamespace(id=config_id),
        repository_id=repository_id,
        source_commit="b" * 40,
        status=status,
        stages=(),
        resolved_definition=SimpleNamespace(
            groups=(
                SimpleNamespace(
                    group_id="package",
                    stages=(
                        SimpleNamespace(
                            stage_id="capture_immutable_image", group_id="package"
                        ),
                    ),
                ),
            )
        ),
        output_values=lambda: {"image_digest": image} if image else {},
    )
    pipeline = SimpleNamespace(id=pipeline_id, project_id=project_id)
    repository = SimpleNamespace(id=repository_id, pipeline_id=pipeline_id)
    deployments = _Deployments(organization_id, pipeline_id)
    service = ReleaseService(
        InMemoryReleaseStore(),
        SimpleNamespace(get=lambda value: run if value == run_id else None),
        SimpleNamespace(get=lambda value: pipeline if value == pipeline_id else None),
        _Projects(organization_id, project_id),
        SimpleNamespace(get_repository=lambda value: repository),
        artifacts or _Artifacts(),
        deployments,
    )
    return service, organization_id, run_id, deployments.target.id


def test_release_is_derived_from_successful_run_and_is_idempotent() -> None:
    service, organization_id, run_id, target_id = _release_service()
    user_id = uuid4()
    release = service.create_verified(
        organization_id=organization_id,
        user_id=user_id,
        run_id=run_id,
        deployment_target_id=target_id,
        idempotency_key="request-one",
    )
    duplicate = service.create_verified(
        organization_id=organization_id,
        user_id=user_id,
        run_id=run_id,
        deployment_target_id=target_id,
        idempotency_key="request-one",
    )
    assert duplicate.id == release.id
    assert release.image_reference.endswith(f"@sha256:{'a' * 64}")
    assert release.image_digest == "a" * 64
    with pytest.raises(FrozenInstanceError):
        release.image_digest = "b" * 64


def test_release_binds_supply_chain_artifact_to_exact_run_commit_and_digest() -> None:
    artifact_id = uuid4()
    artifact = SimpleNamespace(
        id=artifact_id,
        stage_definition_id="capture_immutable_image",
        step_definition_id="bind_sbom",
        name="sbom-binding.json",
        content_type="application/json",
        size_bytes=512,
    )
    documents = {
        artifact_id: json.dumps(
            {
                "status": "AVAILABLE",
                "component_id": "component-1",
                "sbom_sha256": "c" * 64,
                "format": "CycloneDX",
            }
        )
    }
    service, organization_id, run_id, target_id = _release_service(
        artifacts=_Artifacts((artifact,), documents)
    )

    release = service.create_verified(
        organization_id=organization_id,
        user_id=uuid4(),
        run_id=run_id,
        deployment_target_id=target_id,
        idempotency_key=None,
    )

    evidence = next(
        item
        for item in release.artifacts
        if item.reference == f"run-artifact:{artifact_id}"
    )
    assert evidence.sanitized_metadata["run_id"] == str(run_id)
    assert evidence.sanitized_metadata["commit"] == "b" * 40
    assert evidence.sanitized_metadata["image_digest"] == release.image_reference
    assert evidence.sanitized_metadata["component_id"] == "component-1"
    assert evidence.sanitized_metadata["sbom_sha256"] == "c" * 64


@pytest.mark.parametrize(
    ("status", "digest", "message"),
    [
        (ExecutionStatus.FAILED, True, "successful CI run"),
        (ExecutionStatus.PASSED, False, "immutable published image digest"),
        (
            ExecutionStatus.PASSED,
            "example.azurecr.io/api@sha256:not-a-digest",
            "immutable published image digest",
        ),
    ],
)
def test_release_rejects_failed_runs_and_missing_or_forged_digest(
    status, digest, message
) -> None:
    service, organization_id, run_id, target_id = _release_service(status, digest)
    with pytest.raises(OperationNotReadyError, match=message):
        service.create_verified(
            organization_id=organization_id,
            user_id=uuid4(),
            run_id=run_id,
            deployment_target_id=target_id,
            idempotency_key=None,
        )


def test_release_rejects_cross_tenant_target_resolution() -> None:
    service, _organization_id, run_id, target_id = _release_service()
    with pytest.raises(EntityNotFoundError):
        service.create_verified(
            organization_id=uuid4(),
            user_id=uuid4(),
            run_id=run_id,
            deployment_target_id=target_id,
            idempotency_key=None,
        )


class _SessionStore:
    def __init__(self, record: SessionRecord) -> None:
        self.record = record

    async def get_by_token_digest(self, token_digest: str):
        return self.record if token_digest == self.record.token_digest else None


def _session_headers(app, role: Role, *, include_csrf: bool = True):
    token, csrf = f"session-{uuid4()}", f"csrf-{uuid4()}"
    now = datetime.now(UTC)
    principal = AuthenticatedPrincipal(
        subject=str(uuid4()),
        issuer="https://tests.orvion.invalid",
        actor_type=ActorType.USER,
        user_id=uuid4(),
        organization_id=uuid4(),
        roles=frozenset({role.value}),
    )
    app.state.auth_sessions = _SessionStore(
        SessionRecord(
            id=uuid4(),
            token_digest=digest_session_token(token),
            principal=principal,
            csrf_digest=digest_csrf_token(csrf),
            created_at=now,
            expires_at=now + timedelta(hours=1),
        )
    )
    headers = {"Cookie": f"{app.state.auth_cookie_name}={token}"}
    if include_csrf:
        headers["X-CSRF-Token"] = csrf
    return headers


def test_release_creation_requires_auth_rbac_and_csrf(monkeypatch) -> None:
    monkeypatch.setattr(settings, "auth_enabled", False)
    app = create_app(ApplicationContainer())
    path = f"/api/v1/runs/{uuid4()}/releases"
    payload = {"deployment_target_id": str(uuid4())}
    with TestClient(app) as client:
        assert client.post(path, json=payload).status_code == 401
        no_csrf = _session_headers(
            app, Role.ORGANIZATION_OWNER, include_csrf=False
        )
        assert client.post(path, json=payload, headers=no_csrf).status_code == 403
        auditor = _session_headers(app, Role.AUDITOR)
        assert client.post(path, json=payload, headers=auditor).status_code == 403
