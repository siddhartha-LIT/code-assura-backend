import asyncio
import hashlib
import hmac
import json
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.core.exceptions import OperationNotReadyError
from app.crud.memory_project_delivery import InMemoryProjectDeliveryStore
from app.domain.project_delivery import (
    ApprovalDecision,
    BundleItem,
    DeliveryEnvironment,
    DeploymentStatus,
    ProjectCDConfiguration,
    ProjectDeployment,
    ProjectReleaseBundle,
)
from app.schemas.project_delivery import (
    ApprovalDecisionWrite,
    ProjectDeploymentWrite,
    QAEvidenceWrite,
)
from app.services.azure_container_apps_deployment import AzureExecutionLogError
from app.services.project_delivery_service import ProjectDeliveryService
from app.services.project_deployment_executor import ProjectDeploymentExecutor
from app.services.simulated_project_deployment import SimulatedProjectDeploymentAdapter


def _binding(component_id, *, migration=False):
    return {
        "environment": "dev",
        "component_id": str(component_id),
        "container_app_resource_id": f"/apps/{component_id}",
        "managed_environment_resource_id": "/environments/dev",
        "runtime": {"health_path": "/ready"},
        "migrations": [
            {
                "database_target_id": "/databases/main",
                "job_resource_id": "/jobs/migrate",
                "owner_component_id": str(component_id),
            }
        ]
        if migration
        else [],
    }


def _records(component_ids):
    return tuple(
        {
            "component_id": str(component_id),
            "release_id": str(uuid4()),
            "image_reference": f"example.azurecr.io/{component_id}",
            "image_digest": "a" * 64,
            "container_app_resource_id": f"/apps/{component_id}",
            "status": "PENDING",
            "revision": None,
            "health": "NOT_VERIFIED",
        }
        for component_id in component_ids
    )


class Adapter:
    def __init__(self, *, fail_migration=False):
        self.events = []
        self.fail_migration = fail_migration

    async def run_migration(self, binding, migration, deployment_id):
        self.events.append(("migration", binding["component_id"]))
        if self.fail_migration:
            raise RuntimeError("schema verification failed")
        return {
            "status": "SUCCEEDED",
            "execution_id": "migration-1",
            "log_entries": (
                {"stream": "stdout", "content": "alembic upgrade head complete"},
            ),
        }

    async def deploy_component(self, binding, image_reference, deployment_id):
        assert "@sha256:" in image_reference
        self.events.append(("deploy", binding["component_id"]))
        await asyncio.sleep(0)
        return {
            "revision": f"revision-{str(binding['component_id'])[:8]}",
            "events": ["revision created"],
        }

    async def verify_component(self, binding, revision, deployment_id):
        self.events.append(("verify", binding["component_id"]))
        return {
            "health": "HEALTHY",
            "provisioning_state": "Succeeded",
            "running_state": "Running",
            "fqdn": "dev.example.test",
            "events": ["health verified"],
        }

    async def apply_strategy(self, binding, revision, previous_revision):
        self.events.append(("traffic", binding["component_id"]))
        new_weight = int(binding.get("_traffic_percentage_override", 10))
        return {
            "traffic": {revision: new_weight, previous_revision: 100 - new_weight},
            "events": ["canary traffic verified"],
        }


def _scenario(
    adapter,
    observer=None,
    strategy="single_revision",
    environment=DeliveryEnvironment.DEV,
):
    organization_id, project_id, user_id = uuid4(), uuid4(), uuid4()
    backend, frontend, worker = uuid4(), uuid4(), uuid4()
    components = (backend, frontend, worker)
    configuration = ProjectCDConfiguration(
        organization_id=organization_id,
        project_id=project_id,
        version=1,
        environments=(environment,),
        component_ids=components,
        bindings=tuple(
            {
                **_binding(component, migration=component == backend),
                "environment": environment.value,
                "strategy": strategy,
            }
            for component in components
        ),
        dependencies=(
            {
                "component_id": str(frontend),
                "depends_on_component_id": str(backend),
            },
        ),
        approval_policy={},
        created_by_user_id=user_id,
    )
    deployment = ProjectDeployment(
        organization_id=organization_id,
        project_id=project_id,
        bundle_id=uuid4(),
        configuration_id=configuration.id,
        environment=environment,
        status=DeploymentStatus.PENDING,
        component_ids=components,
        component_records=_records(components),
        migration_records=(
            {
                "component_id": str(backend),
                "database_target_id": "/databases/main",
                "job_resource_id": "/jobs/migrate",
                "status": "PENDING",
            },
        ),
        blockers=(),
        idempotency_key_hash="a" * 64,
        created_by_user_id=user_id,
    )
    store = InMemoryProjectDeliveryStore()
    store.add_deployment(deployment)
    result = asyncio.run(
        ProjectDeploymentExecutor(store, adapter).execute(
            deployment, configuration, observer=observer
        )
    )
    return result, adapter.events, (backend, frontend, worker)


def test_dependencies_wait_while_independent_components_can_run():
    result, events, (backend, frontend, worker) = _scenario(Adapter())

    assert result.status is DeploymentStatus.SUCCEEDED
    assert events.index(("deploy", str(frontend))) > events.index(
        ("verify", str(backend))
    )
    assert events.index(("deploy", str(worker))) < events.index(
        ("deploy", str(frontend))
    )
    assert all(
        item["image_reference"].endswith("a" * 64) for item in result.component_records
    )
    assert all(item.get("started_at") for item in result.component_records)
    assert all(item.get("finished_at") for item in result.component_records)
    assert result.migration_records[0].get("started_at")
    assert result.migration_records[0].get("finished_at")


def test_advanced_strategy_runs_after_revision_health_verification():
    result, events, _ = _scenario(Adapter(), strategy="canary")

    assert result.status is DeploymentStatus.SUCCEEDED
    assert all(item["traffic"] for item in result.component_records)
    for item in result.component_records:
        component_id = item["component_id"]
        assert events.index(("traffic", component_id)) > events.index(
            ("verify", component_id)
        )


def test_blue_green_waits_for_manual_cutover():
    result, _, _ = _scenario(Adapter(), strategy="blue_green")

    assert result.status is DeploymentStatus.BLOCKED
    assert result.blockers == ("manual deployment strategy decision is required",)
    assert all(
        item["status"] == "WAITING_CUTOVER" for item in result.component_records
    )
    assert all(
        item["traffic"][item["revision"]] == 0
        for item in result.component_records
    )


def test_manual_blue_green_cutover_completes_only_after_every_component():
    result, _, _ = _scenario(Adapter(), strategy="blue_green")
    configuration = ProjectCDConfiguration(
        organization_id=result.organization_id,
        project_id=result.project_id,
        version=1,
        environments=(DeliveryEnvironment.DEV,),
        component_ids=result.component_ids,
        bindings=tuple(
            {**_binding(component_id), "strategy": "blue_green"}
            for component_id in result.component_ids
        ),
        dependencies=(),
        approval_policy={},
        created_by_user_id=result.created_by_user_id,
        id=result.configuration_id,
    )
    store = InMemoryProjectDeliveryStore()
    store.add_deployment(result)
    executor = ProjectDeploymentExecutor(store, Adapter())

    for component_id in result.component_ids:
        result = asyncio.run(
            executor.decide_strategy(
                result, configuration, component_id, "cutover_new"
            )
        )

    assert result.status is DeploymentStatus.SUCCEEDED
    assert result.blockers == ()
    assert all(item["status"] == "SUCCEEDED" for item in result.component_records)


def test_real_delivery_reports_pipeline_card_outcomes():
    card_events = []

    result, _, _ = _scenario(
        Adapter(),
        lambda stage, status, message, stream=None: card_events.append(
            (stage, status, message)
        ),
    )

    assert result.status is DeploymentStatus.SUCCEEDED
    assert ("deployment_precheck", "PASSED") in {
        (stage, status) for stage, status, _ in card_events
    }
    assert ("run_migration_job", "PASSED") in {
        (stage, status) for stage, status, _ in card_events
    }
    assert ("deploy_application", "PASSED") in {
        (stage, status) for stage, status, _ in card_events
    }
    assert ("health_check", "PASSED") in {
        (stage, status) for stage, status, _ in card_events
    }
    for stage in (
        "migration_precheck",
        "run_migration_job",
        "migration_verification",
        "deploy_application",
        "revision_verification",
        "deployment_status_validation",
        "health_check",
        "promotion_readiness",
    ):
        statuses = [status for name, status, _ in card_events if name == stage]
        assert statuses[0] == "RUNNING"
        assert statuses[-1] == "PASSED"

    messages = "\n".join(message for _, _, message in card_events)
    assert "/jobs/migrate" in messages
    assert "migration-1" in messages
    assert "alembic upgrade head complete" in messages
    assert "@sha256:" in messages
    assert "revision-" in messages
    assert "provisioning=Succeeded" in messages
    assert "running=Running" in messages
    assert "/ready" in messages
    assert "DEV approval decision: not required" in messages
    assert "promotion decision=READY" in messages
    assert {
        "deployment_precheck",
        "migration_precheck",
        "run_migration_job",
        "migration_verification",
        "deploy_application",
        "revision_verification",
        "deployment_status_validation",
        "health_check",
        "approval_gate",
        "promotion_readiness",
    } == {stage for stage, _, _ in card_events}


@pytest.mark.parametrize(
    "environment",
    (
        DeliveryEnvironment.QA,
        DeliveryEnvironment.UAT,
        DeliveryEnvironment.PRE_PROD,
        DeliveryEnvironment.PROD,
    ),
)
def test_non_dev_success_persists_real_evidence_and_lifecycle(environment):
    lifecycle = []
    result, _, _ = _scenario(
        Adapter(),
        lambda stage, status, message, stream=None: lifecycle.append(
            (stage, status, message, stream)
        ),
        environment=environment,
    )

    assert result.status is DeploymentStatus.SUCCEEDED
    assert all(
        item["started_at"] <= item["finished_at"]
        for item in result.component_records
    )
    assert result.migration_records[0]["log_entries"][0]["content"] == (
        "alembic upgrade head complete"
    )
    label = environment.value.replace("_", "-").upper()
    assert any(
        stage == "promotion_readiness" and label in message
        for stage, _, message, _ in lifecycle
    )


class FailedRevisionAdapter(Adapter):
    def __init__(self, *, logs=True):
        super().__init__()
        self.logs = logs

    async def verify_component(self, binding, revision, deployment_id):
        raise AzureExecutionLogError(
            "ACA revision is unhealthy",
            log_entries=(
                {"stream": "stderr", "content": "Container startup failed"},
            )
            if self.logs
            else (),
            log_reason=None if self.logs else "Log Analytics workspace is unavailable",
        )


class FailedMigrationLogAdapter(Adapter):
    async def run_migration(self, binding, migration, deployment_id):
        raise AzureExecutionLogError(
            "alembic upgrade failed",
            log_entries=(
                {"stream": "stderr", "content": "alembic traceback"},
            ),
        )


def test_non_dev_failed_migration_persists_actual_azure_output():
    result, _, _ = _scenario(
        FailedMigrationLogAdapter(), environment=DeliveryEnvironment.QA
    )

    assert result.status is DeploymentStatus.PARTIALLY_DEPLOYED
    migration = result.migration_records[0]
    assert migration["status"] == "FAILED"
    assert migration["log_entries"][0]["content"] == "alembic traceback"


@pytest.mark.parametrize(
    "environment",
    (
        DeliveryEnvironment.QA,
        DeliveryEnvironment.UAT,
        DeliveryEnvironment.PRE_PROD,
        DeliveryEnvironment.PROD,
    ),
)
def test_non_dev_failure_persists_azure_startup_logs(environment):
    result, _, _ = _scenario(FailedRevisionAdapter(), environment=environment)

    assert result.status is DeploymentStatus.FAILED
    failed = [item for item in result.component_records if item["status"] == "FAILED"]
    assert failed
    assert all(
        item["log_entries"][0]["content"] == "Container startup failed"
        for item in failed
    )
    assert all(item["started_at"] <= item["finished_at"] for item in failed)


@pytest.mark.parametrize(
    "environment",
    (
        DeliveryEnvironment.QA,
        DeliveryEnvironment.UAT,
        DeliveryEnvironment.PRE_PROD,
        DeliveryEnvironment.PROD,
    ),
)
def test_non_dev_failure_persists_missing_azure_log_reason(environment):
    result, _, _ = _scenario(
        FailedRevisionAdapter(logs=False), environment=environment
    )

    assert result.status is DeploymentStatus.FAILED
    failed = [item for item in result.component_records if item["status"] == "FAILED"]
    assert failed
    assert all("log_entries" not in item for item in failed)
    assert all(
        item["log_reason"] == "Log Analytics workspace is unavailable"
        for item in failed
    )


def test_failed_migration_blocks_owner_and_dependents_but_preserves_partial_result():
    card_events = []
    result, _, (backend, frontend, worker) = _scenario(
        Adapter(fail_migration=True),
        lambda stage, status, message, stream=None: card_events.append(
            (stage, status, message)
        ),
    )
    records = {item["component_id"]: item for item in result.component_records}

    assert result.status is DeploymentStatus.PARTIALLY_DEPLOYED
    assert records[str(backend)]["status"] == "FAILED"
    assert records[str(frontend)]["status"] == "BLOCKED"
    assert records[str(worker)]["status"] == "SUCCEEDED"
    assert result.migration_records[0]["status"] == "FAILED"
    failure_logs = "\n".join(
        message for _, status, message in card_events if status == "FAILED"
    )
    assert "schema verification failed" in failure_logs


def test_simulation_runs_multi_component_plan_without_azure_evidence():
    result, _, _ = _scenario(SimulatedProjectDeploymentAdapter())

    assert result.status is DeploymentStatus.SIMULATED
    assert result.migration_records[0]["status"] == "SIMULATED"
    assert all(item["status"] == "SIMULATED" for item in result.component_records)
    assert all(item["revision"] is None for item in result.component_records)
    assert all(item["health"] == "NOT_VERIFIED" for item in result.component_records)
    assert all(
        any(str(event).startswith("SIMULATION:") for event in item["events"])
        for item in result.component_records
    )


def test_simulation_failure_is_persisted_and_blocks_dependents():
    class FailingSimulation(SimulatedProjectDeploymentAdapter):
        async def deploy_component(self, binding, image_reference, deployment_id):
            if str(binding["component_id"]) == str(failing_component):
                raise RuntimeError("SIMULATION: configured deployment failure")
            return await super().deploy_component(
                binding, image_reference, deployment_id
            )

    failing_component = uuid4()
    dependent_component = uuid4()
    organization_id, project_id, user_id = uuid4(), uuid4(), uuid4()
    configuration = ProjectCDConfiguration(
        organization_id=organization_id,
        project_id=project_id,
        version=1,
        environments=(DeliveryEnvironment.DEV,),
        component_ids=(failing_component, dependent_component),
        bindings=(_binding(failing_component), _binding(dependent_component)),
        dependencies=(
            {
                "component_id": str(dependent_component),
                "depends_on_component_id": str(failing_component),
            },
        ),
        approval_policy={},
        created_by_user_id=user_id,
    )
    deployment = ProjectDeployment(
        organization_id=organization_id,
        project_id=project_id,
        bundle_id=uuid4(),
        configuration_id=configuration.id,
        environment=DeliveryEnvironment.DEV,
        status=DeploymentStatus.PENDING,
        component_ids=(failing_component, dependent_component),
        component_records=_records((failing_component, dependent_component)),
        migration_records=(),
        blockers=(),
        idempotency_key_hash="d" * 64,
        created_by_user_id=user_id,
    )
    store = InMemoryProjectDeliveryStore()
    store.add_deployment(deployment)

    result = asyncio.run(
        ProjectDeploymentExecutor(store, FailingSimulation()).execute(
            deployment, configuration
        )
    )
    records = {item["component_id"]: item for item in result.component_records}

    assert result.status is DeploymentStatus.FAILED
    assert records[str(failing_component)]["status"] == "FAILED"
    assert records[str(dependent_component)]["status"] == "BLOCKED"
    assert all(item["revision"] is None for item in records.values())


def test_component_rollback_uses_only_previous_immutable_digest():
    organization_id, project_id, user_id, component_id = (
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
    )
    configuration = ProjectCDConfiguration(
        organization_id=organization_id,
        project_id=project_id,
        version=1,
        environments=(DeliveryEnvironment.DEV,),
        component_ids=(component_id,),
        bindings=(_binding(component_id),),
        dependencies=(),
        approval_policy={},
        created_by_user_id=user_id,
    )
    previous = "example.azurecr.io/api@sha256:" + "b" * 64
    deployment = ProjectDeployment(
        organization_id=organization_id,
        project_id=project_id,
        bundle_id=uuid4(),
        configuration_id=configuration.id,
        environment=DeliveryEnvironment.DEV,
        status=DeploymentStatus.SUCCEEDED,
        component_ids=(component_id,),
        component_records=(
            {
                **_records((component_id,))[0],
                "status": "SUCCEEDED",
                "revision": "api--current",
                "health": "HEALTHY",
                "previous_image_reference": previous,
            },
        ),
        migration_records=(),
        blockers=(),
        idempotency_key_hash="c" * 64,
        created_by_user_id=user_id,
    )
    store = InMemoryProjectDeliveryStore()
    store.add_deployment(deployment)
    adapter = Adapter()

    result = asyncio.run(
        ProjectDeploymentExecutor(store, adapter).rollback_component(
            deployment, configuration, component_id
        )
    )

    record = result.component_records[0]
    assert result.status is DeploymentStatus.PARTIALLY_DEPLOYED
    assert record["status"] == "ROLLED_BACK"
    assert record["image_reference"] == previous
    assert record["image_digest"] == "b" * 64


def test_component_rollback_rejects_mutable_previous_image():
    result, _, (_, _, component_id) = _scenario(Adapter())
    store = InMemoryProjectDeliveryStore()
    store.add_deployment(result)
    configuration = ProjectCDConfiguration(
        organization_id=result.organization_id,
        project_id=result.project_id,
        version=1,
        environments=(DeliveryEnvironment.DEV,),
        component_ids=result.component_ids,
        bindings=tuple(_binding(item) for item in result.component_ids),
        dependencies=(),
        approval_policy={},
        created_by_user_id=result.created_by_user_id,
    )

    with pytest.raises(OperationNotReadyError, match="previous immutable image"):
        asyncio.run(
            ProjectDeploymentExecutor(store, Adapter()).rollback_component(
                result, configuration, component_id
            )
        )


def test_approval_and_signed_qa_evidence_release_exact_digest_gates():
    organization_id, project_id, user_id = uuid4(), uuid4(), uuid4()
    component_id = uuid4()
    deployment = ProjectDeployment(
        organization_id=organization_id,
        project_id=project_id,
        bundle_id=uuid4(),
        configuration_id=uuid4(),
        environment=DeliveryEnvironment.QA,
        status=DeploymentStatus.BLOCKED,
        component_ids=(component_id,),
        component_records=_records((component_id,)),
        migration_records=(),
        blockers=(
            "required deployment approval has not been supplied",
            "required QAOps evidence has not been supplied",
        ),
        idempotency_key_hash="b" * 64,
        created_by_user_id=user_id,
    )
    store = InMemoryProjectDeliveryStore()
    store.add_deployment(deployment)

    class Projects:
        @staticmethod
        def get_for_organization(requested_project, requested_org):
            assert (requested_project, requested_org) == (project_id, organization_id)
            return object()

    service = ProjectDeliveryService(
        store, Projects(), None, None, None, None, qaops_hmac_secret="qa-secret"
    )
    approval = service.record_approval(
        organization_id,
        project_id,
        deployment.id,
        user_id,
        ApprovalDecisionWrite(
            gate="qa", decision=ApprovalDecision.APPROVED, reason="QA owner approved"
        ),
    )
    digest_map = {str(component_id): "a" * 64}
    signed_payload = {
        "provider": "qaops",
        "external_run_id": "qa-run-123",
        "outcome": "PASSED",
        "digest_map": digest_map,
    }
    signature = hmac.new(
        b"qa-secret",
        json.dumps(signed_payload, separators=(",", ":"), sort_keys=True).encode(),
        hashlib.sha256,
    ).hexdigest()
    evidence = service.record_qa_evidence(
        organization_id,
        project_id,
        deployment.id,
        user_id,
        QAEvidenceWrite(
            **signed_payload,
            signature=signature,
        ),
    )
    updated = store.get_deployment(organization_id, deployment.id)

    assert approval.digest_map == digest_map
    assert evidence.digest_map == digest_map
    assert updated.status is DeploymentStatus.PENDING
    assert updated.blockers == ()


def _promotion_scenario(
    *,
    approval_required=True,
    adapter=None,
    environments=None,
    qa_evidence_required=False,
):
    organization_id, project_id, user_id, component_id = (
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
    )
    environments = environments or (
        DeliveryEnvironment.DEV,
        DeliveryEnvironment.QA,
        DeliveryEnvironment.UAT,
        DeliveryEnvironment.PROD,
    )
    store = InMemoryProjectDeliveryStore()
    bundle = store.add_bundle(
        ProjectReleaseBundle(
            organization_id=organization_id,
            project_id=project_id,
            version=1,
            items=(
                BundleItem(
                    component_id=component_id,
                    pipeline_id=uuid4(),
                    release_id=uuid4(),
                    source_commit="a" * 40,
                    registry_resource_id="/registries/shared",
                    image_reference="example.azurecr.io/api",
                    image_digest="b" * 64,
                    evidence=("image", "test_result", "security_result"),
                ),
            ),
            eligibility="eligible",
            created_by_user_id=user_id,
        )
    )
    configuration = store.add_configuration(
        ProjectCDConfiguration(
            organization_id=organization_id,
            project_id=project_id,
            version=1,
            environments=environments,
            component_ids=(component_id,),
            bindings=tuple(
                {
                    **_binding(component_id),
                    "environment": environment.value,
                    "managed_environment_resource_id": (
                        f"/environments/{environment.value}"
                    ),
                    "container_app_resource_id": (
                        f"/apps/api-{environment.value}"
                    ),
                }
                for environment in environments
            ),
            dependencies=(),
            approval_policy={
                "required_before_promotion": approval_required,
                "required_qa_evidence": qa_evidence_required,
            },
            created_by_user_id=user_id,
        )
    )

    class Projects:
        @staticmethod
        def get_for_organization(requested_project, requested_org):
            assert (requested_project, requested_org) == (project_id, organization_id)
            return SimpleNamespace(name="Promotion project")

    service = ProjectDeliveryService(
        store,
        Projects(),
        None,
        None,
        None,
        None,
        deployment_adapter=adapter or Adapter(),
    )
    deployment = service.create_deployment(
        organization_id,
        project_id,
        user_id,
        ProjectDeploymentWrite(
            bundle_id=bundle.id,
            configuration_id=configuration.id,
            environment=DeliveryEnvironment.DEV,
            component_ids=[component_id],
            idempotency_key="initial-dev",
        ),
    )
    return service, store, deployment, (organization_id, project_id, user_id)


def test_qa_evidence_gate_applies_only_to_qa():
    service, _, dev, ids = _promotion_scenario(
        approval_required=False, qa_evidence_required=True
    )
    organization_id, project_id, user_id = ids

    assert "required QAOps evidence has not been supplied" not in dev.blockers
    for environment, expected_blocked in (
        (DeliveryEnvironment.QA, True),
        (DeliveryEnvironment.UAT, False),
        (DeliveryEnvironment.PROD, False),
    ):
        deployment = service.create_deployment(
            organization_id,
            project_id,
            user_id,
            ProjectDeploymentWrite(
                bundle_id=dev.bundle_id,
                configuration_id=dev.configuration_id,
                environment=environment,
                component_ids=list(dev.component_ids),
                idempotency_key=f"qa-policy-{environment.value}",
            ),
        )
        assert (
            "required QAOps evidence has not been supplied" in deployment.blockers
        ) is expected_blocked


@pytest.mark.parametrize(
    "environments",
    (
        (
            DeliveryEnvironment.DEV,
            DeliveryEnvironment.UAT,
            DeliveryEnvironment.PROD,
        ),
        (
            DeliveryEnvironment.DEV,
            DeliveryEnvironment.PRE_PROD,
            DeliveryEnvironment.PROD,
        ),
    ),
)
def test_qa_evidence_gate_does_not_block_profiles_without_qa(environments):
    service, _, dev, ids = _promotion_scenario(
        approval_required=False,
        environments=environments,
        qa_evidence_required=True,
    )
    organization_id, project_id, user_id = ids

    assert not dev.blockers
    for environment in environments[1:]:
        deployment = service.create_deployment(
            organization_id,
            project_id,
            user_id,
            ProjectDeploymentWrite(
                bundle_id=dev.bundle_id,
                configuration_id=dev.configuration_id,
                environment=environment,
                component_ids=list(dev.component_ids),
                idempotency_key=f"qa-free-{environment.value}",
            ),
        )
        assert (
            "required QAOps evidence has not been supplied" not in deployment.blockers
        )


def test_dev_success_waits_for_approval_then_promotes_same_digest_sequentially():
    service, store, dev, ids = _promotion_scenario()
    organization_id, project_id, user_id = ids

    asyncio.run(service.execute_deployment(organization_id, project_id, dev.id))
    deployments = store.list_deployments(organization_id, project_id)
    qa = next(
        item for item in deployments if item.environment is DeliveryEnvironment.QA
    )

    assert qa.status is DeploymentStatus.BLOCKED
    assert {item.environment for item in deployments} == {
        DeliveryEnvironment.DEV,
        DeliveryEnvironment.QA,
    }

    qa_payload = ApprovalDecisionWrite(
        gate="qa", decision=ApprovalDecision.APPROVED, reason="Promote bundle"
    )
    first = asyncio.run(
        service.approve_and_promote(
            organization_id, project_id, qa.id, user_id, qa_payload
        )
    )
    repeated = asyncio.run(
        service.approve_and_promote(
            organization_id, project_id, qa.id, user_id, qa_payload
        )
    )
    deployments = store.list_deployments(organization_id, project_id)
    assert first.id == repeated.id
    assert len(store.list_approvals(organization_id, qa.id)) == 1

    uat = next(
        item for item in deployments if item.environment is DeliveryEnvironment.UAT
    )
    assert uat.status is DeploymentStatus.BLOCKED
    assert len(deployments) == 3

    asyncio.run(
        service.approve_and_promote(
            organization_id,
            project_id,
            uat.id,
            user_id,
            ApprovalDecisionWrite(
                gate="uat",
                decision=ApprovalDecision.APPROVED,
                reason="Promote bundle",
            ),
        )
    )
    deployments = store.list_deployments(organization_id, project_id)
    prod = next(
        item for item in deployments if item.environment is DeliveryEnvironment.PROD
    )
    assert prod.status is DeploymentStatus.BLOCKED

    asyncio.run(
        service.approve_and_promote(
            organization_id,
            project_id,
            prod.id,
            user_id,
            ApprovalDecisionWrite(
                gate="production",
                decision=ApprovalDecision.APPROVED,
                reason="Promote bundle",
            ),
        )
    )
    deployments = store.list_deployments(organization_id, project_id)
    chronological = sorted(deployments, key=lambda item: item.created_at)
    assert [item.environment for item in chronological] == [
        DeliveryEnvironment.DEV,
        DeliveryEnvironment.QA,
        DeliveryEnvironment.UAT,
        DeliveryEnvironment.PROD,
    ]
    assert all(item.bundle_id == dev.bundle_id for item in deployments)
    assert all(item.status is DeploymentStatus.SUCCEEDED for item in deployments)
    assert all(
        item.component_records[0]["image_digest"] == "b" * 64
        for item in deployments
    )
    assert qa.component_records[0]["promotion_source_deployment_id"] == str(dev.id)
    assert uat.component_records[0]["promotion_source_deployment_id"] == str(qa.id)
    assert prod.component_records[0]["promotion_source_deployment_id"] == str(uat.id)


def test_promotion_uses_next_selected_environment_without_qa():
    environments = (
        DeliveryEnvironment.DEV,
        DeliveryEnvironment.UAT,
        DeliveryEnvironment.PROD,
    )
    service, store, dev, ids = _promotion_scenario(
        approval_required=False, environments=environments
    )
    organization_id, project_id, _ = ids

    asyncio.run(service.execute_deployment(organization_id, project_id, dev.id))

    deployments = sorted(
        store.list_deployments(organization_id, project_id),
        key=lambda item: item.created_at,
    )
    assert tuple(item.environment for item in deployments) == environments
    assert all(item.status is DeploymentStatus.SUCCEEDED for item in deployments)
    assert all(
        item.component_records[0]["image_digest"] == "b" * 64
        for item in deployments
    )


def test_automatic_promotion_keeps_observer_for_non_dev_stages():
    environments = (
        DeliveryEnvironment.DEV,
        DeliveryEnvironment.UAT,
        DeliveryEnvironment.PRE_PROD,
        DeliveryEnvironment.PROD,
    )
    service, _, dev, ids = _promotion_scenario(
        approval_required=False, environments=environments
    )
    organization_id, project_id, _ = ids
    events = []

    asyncio.run(
        service.execute_deployment(
            organization_id,
            project_id,
            dev.id,
            observer=lambda stage, status, message, stream=None: events.append(
                (stage, status, message, stream)
            ),
        )
    )

    readiness = [
        message for stage, _, message, _ in events if stage == "promotion_readiness"
    ]
    assert any("UAT" in message for message in readiness)
    assert any("PRE-PROD" in message for message in readiness)
    assert any("PROD" in message for message in readiness)


def test_pre_prod_is_distinct_and_uses_its_own_approval_gate():
    environments = (
        DeliveryEnvironment.DEV,
        DeliveryEnvironment.PRE_PROD,
        DeliveryEnvironment.PROD,
    )
    service, store, dev, ids = _promotion_scenario(environments=environments)
    organization_id, project_id, user_id = ids

    asyncio.run(service.execute_deployment(organization_id, project_id, dev.id))
    pre_prod = next(
        item
        for item in store.list_deployments(organization_id, project_id)
        if item.environment is DeliveryEnvironment.PRE_PROD
    )
    assert pre_prod.status is DeploymentStatus.BLOCKED
    assert pre_prod.component_records[0]["promotion_source_deployment_id"] == str(
        dev.id
    )

    with pytest.raises(OperationNotReadyError, match="pre_production approval gate"):
        service.record_approval(
            organization_id,
            project_id,
            pre_prod.id,
            user_id,
            ApprovalDecisionWrite(
                gate="uat",
                decision=ApprovalDecision.APPROVED,
                reason="Wrong environment gate",
            ),
        )

    asyncio.run(
        service.approve_and_promote(
            organization_id,
            project_id,
            pre_prod.id,
            user_id,
            ApprovalDecisionWrite(
                gate="pre_production",
                decision=ApprovalDecision.APPROVED,
                reason="Promote verified PRE-PROD release",
            ),
        )
    )
    deployments = store.list_deployments(organization_id, project_id)
    prod = next(
        item for item in deployments if item.environment is DeliveryEnvironment.PROD
    )
    assert pre_prod.environment is not DeliveryEnvironment.UAT
    assert store.get_deployment(
        organization_id, pre_prod.id
    ).status is DeploymentStatus.SUCCEEDED
    assert prod.status is DeploymentStatus.BLOCKED
    assert prod.component_records[0]["image_digest"] == "b" * 64
    assert prod.component_records[0]["promotion_source_deployment_id"] == str(
        pre_prod.id
    )


def test_promotion_rejects_source_digest_that_differs_from_bundle():
    service, store, dev, ids = _promotion_scenario(approval_required=False)
    organization_id, project_id, _ = ids
    tampered_record = {**dev.component_records[0], "image_digest": "c" * 64}
    tampered = replace(
        dev,
        status=DeploymentStatus.SUCCEEDED,
        component_records=(tampered_record,),
    )
    store.update_deployment(tampered)
    configuration = store.get_configuration(
        organization_id, tampered.configuration_id
    )

    with pytest.raises(OperationNotReadyError, match="immutable release bundle"):
        asyncio.run(service._promote_after_success(tampered, configuration))

    assert store.list_deployments(organization_id, project_id) == (tampered,)


def test_rejection_stops_promotion_chain():
    service, store, dev, ids = _promotion_scenario()
    organization_id, project_id, user_id = ids
    asyncio.run(service.execute_deployment(organization_id, project_id, dev.id))
    qa = next(
        item
        for item in store.list_deployments(organization_id, project_id)
        if item.environment is DeliveryEnvironment.QA
    )

    asyncio.run(
        service.approve_and_promote(
            organization_id,
            project_id,
            qa.id,
            user_id,
            ApprovalDecisionWrite(
                gate="qa", decision=ApprovalDecision.REJECTED, reason="Not ready"
            ),
        )
    )

    deployments = store.list_deployments(organization_id, project_id)
    assert len(deployments) == 2
    assert (
        store.get_deployment(organization_id, qa.id).status
        is DeploymentStatus.BLOCKED
    )


def test_failed_environment_stops_automatic_promotion_chain():
    class FailingQAAdapter(Adapter):
        async def deploy_component(self, binding, image_reference, deployment_id):
            if binding["environment"] == "qa":
                raise RuntimeError("QA deployment failed")
            return await super().deploy_component(
                binding, image_reference, deployment_id
            )

    service, store, dev, ids = _promotion_scenario(
        approval_required=False, adapter=FailingQAAdapter()
    )
    organization_id, project_id, _ = ids

    asyncio.run(service.execute_deployment(organization_id, project_id, dev.id))
    deployments = store.list_deployments(organization_id, project_id)
    statuses = {item.environment: item.status for item in deployments}

    assert statuses == {
        DeliveryEnvironment.DEV: DeploymentStatus.SUCCEEDED,
        DeliveryEnvironment.QA: DeploymentStatus.FAILED,
    }
