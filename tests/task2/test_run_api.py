from dataclasses import replace
from uuid import uuid4

from app.domain.runs.status import ExecutionStatus


def create_run(harness, seeded, **overrides):
    payload = {
        "config_version_id": str(seeded.config_version_id),
        "source_commit": "f00dbabe",
        "source_branch": "feature/cosmic-map",
        "trigger_type": "Manual",
        "triggered_by": "devops.engineer@example.invalid",
        **overrides,
    }
    return harness.client.post(
        f"/api/v1/pipelines/{seeded.pipeline_id}/runs", json=payload
    )


def test_run_create_list_detail_preserves_exact_references_and_metadata(harness) -> None:
    seeded = harness.seed_pipeline(suffix="run")
    created = create_run(harness, seeded)
    assert created.status_code == 201
    body = created.json()
    assert body["pipeline_id"] == str(seeded.pipeline_id)
    assert body["config_version_id"] == str(seeded.config_version_id)
    assert body["resolved_definition_id"] == str(seeded.resolved_definition_id)
    assert body["source_commit"] == "f00dbabe"
    assert body["source_branch"] == "feature/cosmic-map"
    assert body["trigger_type"] == "Manual"
    assert body["triggered_by"] == "devops.engineer@example.invalid"

    run_id = body["id"]
    detail = harness.client.get(f"/api/v1/runs/{run_id}")
    assert detail.status_code == 200
    assert detail.json() == body

    page = harness.client.get(
        f"/api/v1/pipelines/{seeded.pipeline_id}/runs?offset=0&limit=1"
    ).json()
    assert set(page) == {"items", "offset", "limit", "total"}
    assert (page["offset"], page["limit"], page["total"]) == (0, 1, 1)
    assert page["items"][0]["id"] == run_id

    stored = harness.container.pipeline_runs.get(uuid_from(run_id))
    assert stored.config_version.id == seeded.config_version_id
    assert stored.resolved_definition.id == seeded.resolved_definition_id


def test_run_creation_only_records_pending_execution_and_invokes_no_executor(harness) -> None:
    seeded = harness.seed_pipeline(suffix="no-executor")
    response = create_run(harness, seeded)
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "PENDING"
    assert all(stage["status"] == "PENDING" for stage in body["stages"])
    assert all(
        step["status"] == "PENDING"
        for stage in body["stages"]
        for step in stage["steps"]
    )
    assert not hasattr(harness.container, "queue")
    assert not hasattr(harness.container, "runner")
    assert not hasattr(harness.container.pipeline_runs, "executor")


def test_run_requires_published_configuration_and_uses_auto_resolution(harness) -> None:
    project = harness.container.projects.create("Unconfigured")
    repository = harness.container.repositories.create(
        project.id, "generic", "unconfigured", "team/unconfigured", "trunk"
    )
    pipeline = harness.container.pipelines.create(repository.id, "No config")
    no_config = harness.client.post(
        f"/api/v1/pipelines/{pipeline.id}/runs", json={}
    )
    assert no_config.status_code == 409
    assert no_config.json()["error"]["code"] == "OPERATION_NOT_READY"

    resolved = harness.seed_pipeline(suffix="auto-resolved")
    created = create_run(harness, resolved)
    assert created.status_code == 201
    assert created.json()["resolved_definition_id"] == str(
        resolved.resolved_definition_id
    )


def test_stage_and_step_list_detail_preserve_arbitrary_names(harness) -> None:
    seeded = harness.seed_pipeline(suffix="stage-step")
    run = create_run(harness, seeded).json()
    run_id = run["id"]

    stages = harness.client.get(
        f"/api/v1/runs/{run_id}/stages?offset=0&limit=1"
    ).json()
    assert set(stages) == {"items", "offset", "limit", "total"}
    assert (stages["offset"], stages["limit"], stages["total"]) == (0, 1, 2)
    assert stages["items"][0]["stage_definition_id"] == "assemble-nebula"
    assert stages["items"][0]["name"] == "Assemble Nebula"

    stage = harness.client.get(
        f"/api/v1/runs/{run_id}/stages/assemble-nebula"
    )
    assert stage.status_code == 200
    assert [step["step_definition_id"] for step in stage.json()["steps"]] == [
        "collect-stardust",
        "shape-orbit",
    ]
    assert stage.json()["steps"][1]["name"] == "Shape Orbit"

    step = harness.client.get(
        f"/api/v1/runs/{run_id}/stages/assemble-nebula/steps/shape-orbit"
    )
    assert step.status_code == 200
    assert step.json()["depends_on"] == ["collect-stardust"]


def test_stage_step_and_run_not_found_contracts(harness) -> None:
    assert harness.client.get(f"/api/v1/runs/{uuid4()}").status_code == 404
    seeded = harness.seed_pipeline(suffix="missing-execution")
    run_id = create_run(harness, seeded).json()["id"]
    missing_stage = harness.client.get(
        f"/api/v1/runs/{run_id}/stages/nonexistent-stage"
    )
    missing_step = harness.client.get(
        f"/api/v1/runs/{run_id}/stages/assemble-nebula/steps/nonexistent-step"
    )
    for response in (missing_stage, missing_step):
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "NOT_FOUND"


def test_run_and_stage_counters_are_derived_from_execution_state(harness) -> None:
    from app.domain.pipelines.definitions import (
        ControlledCommand,
        StageDefinition,
        StepDefinition,
    )

    action = ControlledCommand(("tool", "counter-action"))
    stages = tuple(
        StageDefinition(
            stage_id=stage_id,
            name=stage_name,
            order=index,
            depends_on=(() if index == 0 else (f"counter-{index - 1}",)),
            steps=tuple(
                StepDefinition(
                    step_id=f"{stage_id}-step-{step_index}",
                    name=f"{stage_name} Step {step_index}",
                    order=step_index,
                    operation=action,
                )
                for step_index in range(2)
            ),
        )
        for index, (stage_id, stage_name) in enumerate(
            (
                ("counter-0", "Completed Custom"),
                ("counter-1", "Running Custom"),
                ("counter-2", "Failed Custom"),
                ("counter-3", "Blocked Custom"),
            )
        )
    )
    seeded = harness.seed_pipeline(stages=stages, suffix="counters")
    run_id = uuid_from(create_run(harness, seeded).json()["id"])
    run = harness.container.pipeline_runs.get(run_id)

    stage_statuses = (
        ExecutionStatus.PASSED,
        ExecutionStatus.RUNNING,
        ExecutionStatus.FAILED,
        ExecutionStatus.BLOCKED,
    )
    step_statuses = (
        (ExecutionStatus.PASSED, ExecutionStatus.PASSED),
        (ExecutionStatus.PASSED, ExecutionStatus.RUNNING),
        (ExecutionStatus.FAILED, ExecutionStatus.BLOCKED),
        (ExecutionStatus.BLOCKED, ExecutionStatus.BLOCKED),
    )
    updated_stages = tuple(
        replace(
            stage,
            status=stage_status,
            steps=tuple(
                replace(step, status=step_status)
                for step, step_status in zip(stage.steps, statuses, strict=True)
            ),
        )
        for stage, stage_status, statuses in zip(
            run.stages, stage_statuses, step_statuses, strict=True
        )
    )
    harness.run_store.add(
        replace(run, status=ExecutionStatus.FAILED, stages=updated_stages)
    )

    detail = harness.client.get(f"/api/v1/runs/{run_id}").json()
    assert detail["counters"] == {
        "total_stages": 4,
        "completed_stages": 3,
        "failed_stages": 1,
        "blocked_stages": 1,
        "running_stages": 1,
        "total_steps": 8,
        "completed_steps": 7,
        "failed_steps": 1,
        "blocked_steps": 3,
        "running_steps": 1,
    }
    stage_details = {stage["stage_definition_id"]: stage for stage in detail["stages"]}
    assert stage_details["counter-1"]["counters"] == {
        "total_steps": 2,
        "completed_steps": 1,
        "failed_steps": 0,
        "blocked_steps": 0,
        "running_steps": 1,
    }


def test_run_pagination_uses_consistent_contract(harness) -> None:
    seeded = harness.seed_pipeline(suffix="run-pages")
    run_ids = [create_run(harness, seeded).json()["id"] for _ in range(3)]
    page = harness.client.get(
        f"/api/v1/pipelines/{seeded.pipeline_id}/runs?offset=1&limit=1"
    ).json()
    assert set(page) == {"items", "offset", "limit", "total"}
    assert (page["offset"], page["limit"], page["total"]) == (1, 1, 3)
    assert page["items"][0]["id"] in run_ids


def uuid_from(value: str):
    from uuid import UUID

    return UUID(value)
