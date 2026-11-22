import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from app.core.exceptions import OperationNotReadyError
from app.crud.memory_project_delivery import InMemoryProjectDeliveryStore
from app.domain.project_delivery import (
    DeliveryEnvironment,
    DeploymentStatus,
    ProjectCDConfiguration,
)
from app.domain.releases import ReleaseArtifactKind, ReleaseStatus
from app.domain.runs.status import ExecutionStatus
from app.schemas.runs import LocalPipelineRunCreateRequest
from app.services.execution_queue_service import ExistingEngineRunner
from app.services.project_delivery_service import ProjectDeliveryService


def test_full_cicd_is_an_explicit_run_mode() -> None:
    payload = LocalPipelineRunCreateRequest(
        repository_id=uuid4(), branch="main", mode="full_cicd"
    )
    assert payload.mode == "full_cicd"


def test_existing_runner_calls_post_execution_after_ci() -> None:
    async def scenario() -> None:
        execution = SimpleNamespace(execute=AsyncMock())
        callback = AsyncMock()
        runner = ExistingEngineRunner(
            execution,
            None,
            None,
            None,
            enabled=True,
            post_execution=callback,
        )
        request = SimpleNamespace(run_id=uuid4())
        await runner.execute(request)
        execution.execute.assert_awaited_once_with(request.run_id)
        callback.assert_awaited_once_with(request)

    asyncio.run(scenario())


def test_existing_runner_executes_an_already_queued_run_without_reclaiming() -> None:
    async def scenario() -> None:
        run_id = uuid4()
        queued_run = SimpleNamespace(id=run_id, status=ExecutionStatus.QUEUED)
        execution = SimpleNamespace(
            execute=AsyncMock(),
            execute_claimed=AsyncMock(),
        )
        runs = SimpleNamespace(get=Mock(return_value=queued_run))
        runner = ExistingEngineRunner(
            execution,
            runs,
            None,
            None,
            enabled=True,
        )

        await runner.execute(SimpleNamespace(run_id=run_id))

        execution.execute_claimed.assert_awaited_once_with(queued_run)
        execution.execute.assert_not_awaited()

    asyncio.run(scenario())


def test_existing_runner_retries_delivery_without_rerunning_terminal_ci() -> None:
    async def scenario() -> None:
        run_id = uuid4()
        execution = SimpleNamespace(execute=AsyncMock())
        runs = SimpleNamespace(
            get=Mock(return_value=SimpleNamespace(status=ExecutionStatus.FAILED))
        )
        callback = AsyncMock()
        runner = ExistingEngineRunner(
            execution,
            runs,
            None,
            None,
            enabled=True,
            post_execution=callback,
        )
        request = SimpleNamespace(run_id=run_id)

        await runner.execute(request)

        execution.execute.assert_not_awaited()
        callback.assert_awaited_once_with(request)

    asyncio.run(scenario())


def test_full_cicd_reports_missing_saved_dev_configuration() -> None:
    organization_id, project_id = uuid4(), uuid4()
    projects = Mock()
    projects.get_for_organization.return_value = SimpleNamespace(id=project_id)
    service = ProjectDeliveryService(
        InMemoryProjectDeliveryStore(),
        projects,
        Mock(),
        Mock(),
        Mock(),
        Mock(),
    )
    blockers = service.automatic_dev_blockers(
        organization_id, project_id, uuid4(), uuid4()
    )
    assert blockers == [
        "Full CI/CD requires a saved CD configuration containing this component "
        "and DEV"
    ]


def test_full_cicd_resolves_component_from_latest_dev_configuration() -> None:
    organization_id, project_id, pipeline_id = uuid4(), uuid4(), uuid4()
    selected = SimpleNamespace(id=uuid4())
    stale_last_item = SimpleNamespace(id=uuid4())
    store = InMemoryProjectDeliveryStore()
    store.add_configuration(
        ProjectCDConfiguration(
            organization_id=organization_id,
            project_id=project_id,
            version=1,
            environments=(DeliveryEnvironment.DEV,),
            component_ids=(selected.id,),
            bindings=(
                {"environment": "dev", "component_id": str(selected.id)},
            ),
            dependencies=(),
            approval_policy={},
            created_by_user_id=uuid4(),
        )
    )
    projects = Mock()
    projects.get_for_organization.return_value = SimpleNamespace(id=project_id)
    components = Mock()
    components.list.return_value = ([selected, stale_last_item], 2)
    service = ProjectDeliveryService(
        store, projects, Mock(), components, Mock(), Mock()
    )

    resolved = service.automatic_dev_component(
        organization_id, project_id, pipeline_id
    )

    assert resolved.id == selected.id


@pytest.mark.parametrize(
    ("component_count", "failure"),
    ((1, None), (2, None), (5, None), (2, "missing_image"), (2, "missing_release")),
)
def test_automatic_dev_handoff_builds_complete_immutable_bundle(
    monkeypatch, component_count, failure
) -> None:
    organization_id, project_id, actor_id, run_id = (
        uuid4(), uuid4(), uuid4(), uuid4()
    )
    pipelines_list = [
        SimpleNamespace(id=uuid4(), project_id=project_id)
        for _ in range(component_count)
    ]
    components_list = [SimpleNamespace(id=uuid4()) for _ in range(component_count)]
    components_by_pipeline = {
        pipeline.id: component
        for pipeline, component in zip(
            pipelines_list, components_list, strict=True
        )
    }
    store = InMemoryProjectDeliveryStore()
    configuration = store.add_configuration(
        ProjectCDConfiguration(
            organization_id=organization_id,
            project_id=project_id,
            version=1,
            environments=(DeliveryEnvironment.DEV,),
            component_ids=tuple(item.id for item in components_list),
            bindings=tuple(
                {"environment": "dev", "component_id": str(item.id)}
                for item in components_list
            ),
            dependencies=(),
            approval_policy={"required_qa_evidence": True},
            created_by_user_id=actor_id,
        )
    )
    projects = Mock()
    projects.get_for_organization.return_value = SimpleNamespace(id=project_id)
    pipelines = Mock()
    pipelines.get.side_effect = lambda pipeline_id: next(
        item for item in pipelines_list if item.id == pipeline_id
    )
    pipelines.list.return_value = (pipelines_list, component_count)
    components = Mock()
    components.list.side_effect = lambda pipeline_id, *_: (
        [components_by_pipeline[pipeline_id]],
        1,
    )
    targets = {pipeline.id: uuid4() for pipeline in pipelines_list}
    releases_by_pipeline = {}
    for index, (pipeline, component) in enumerate(
        zip(pipelines_list, components_list, strict=True), start=1
    ):
        digest = f"{index:064x}"
        evidence = [
            SimpleNamespace(kind=ReleaseArtifactKind.TEST_RESULT),
            SimpleNamespace(kind=ReleaseArtifactKind.SECURITY_RESULT),
        ]
        if not (failure == "missing_image" and index == component_count):
            evidence.append(SimpleNamespace(kind=ReleaseArtifactKind.IMAGE))
        releases_by_pipeline[pipeline.id] = SimpleNamespace(
            id=uuid4(),
            project_id=project_id,
            pipeline_id=pipeline.id,
            status=ReleaseStatus.READY,
            deployment_target_id=targets[pipeline.id],
            artifacts=tuple(evidence),
            source_commit=f"{index:040x}",
            registry_resource_id="/registries/shared",
            image_reference=f"registry/component-{component.id}@sha256:{digest}",
            image_digest=digest,
        )
    releases = Mock()
    releases.run_for_handoff.return_value = SimpleNamespace(
        id=run_id, pipeline_id=pipelines_list[0].id, trigger_type="MANUAL_CICD"
    )
    releases.matching_target.side_effect = lambda _org, pipeline_id, _binding: (
        SimpleNamespace(id=targets[pipeline_id])
    )
    releases.list_by_run.return_value = (releases_by_pipeline[pipelines_list[0].id],)
    releases.list.side_effect = lambda _org, pipeline_id, *_: (
        ((), 0)
        if failure == "missing_release" and pipeline_id == pipelines_list[-1].id
        else ((releases_by_pipeline[pipeline_id],), 1)
    )
    releases.get.side_effect = lambda _org, release_id: next(
        item for item in releases_by_pipeline.values() if item.id == release_id
    )
    service = ProjectDeliveryService(
        store, projects, pipelines, components, releases, Mock()
    )
    governance = Mock()
    service.bind_governance_service(governance)
    deployment = SimpleNamespace(id=uuid4(), status=DeploymentStatus.PENDING)
    service.create_deployment = Mock(return_value=deployment)
    service.execute_deployment = AsyncMock(return_value=deployment)
    monkeypatch.setattr(
        "app.services.project_delivery_service.is_release_eligible_run",
        lambda _run: True,
    )

    if failure is not None:
        expected = (
            "required image"
            if failure == "missing_image"
            else "waiting for an eligible"
        )
        with pytest.raises(OperationNotReadyError, match=expected):
            asyncio.run(
                service.start_automatic_dev_delivery(
                    organization_id, project_id, run_id
                )
            )
        assert store.list_bundles(organization_id, project_id) == ()
        governance.process_release_bundle_shadow.assert_not_called()
        service.create_deployment.assert_not_called()
        return

    asyncio.run(
        service.start_automatic_dev_delivery(organization_id, project_id, run_id)
    )

    bundle = store.list_bundles(organization_id, project_id)[0]
    governance.process_release_bundle_shadow.assert_called_once_with(
        organization_id, actor_id, project_id, bundle
    )
    deployment_payload = service.create_deployment.call_args.args[-1]
    assert {item.component_id for item in bundle.items} == {
        item.id for item in components_list
    }
    assert {item.image_digest for item in bundle.items} == {
        release.image_digest for release in releases_by_pipeline.values()
    }
    assert set(deployment_payload.component_ids) == {
        item.id for item in components_list
    }
    assert deployment_payload.configuration_id == configuration.id
