import asyncio
from uuid import UUID, uuid4

from app.domain.pipelines.definitions import StageDefinition
from tests.task3.conftest import TEST_ORGANIZATION_ID, command_step


def sample_stages():
    return (
        StageDefinition(
            "environment-check",
            "Environment Check",
            10,
            (command_step("python-version"),),
        ),
        StageDefinition(
            "quality-whatever",
            "Quality Whatever",
            1,
            (command_step("prove-real-execution"),),
            ("environment-check",),
        ),
    )


def create_run(harness, pipeline_id, config_id):
    return harness.client.post(
        f"/api/v1/pipelines/{pipeline_id}/runs",
        json={
            "config_version_id": str(config_id),
            "source_branch": "demo/task3",
            "trigger_type": "Manual",
            "triggered_by": "task3-test",
        },
    )


def test_create_run_stays_pending_and_does_not_invoke_executor(
    execution_api_harness,
) -> None:
    pipeline, config, _ = execution_api_harness.seed(sample_stages(), "create")

    response = create_run(execution_api_harness, pipeline.id, config.id)

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "PENDING"
    assert execution_api_harness.executor.calls == []
    assert all(stage["status"] == "PENDING" for stage in body["stages"])
    assert all(
        step["started_at"] is None
        and step["finished_at"] is None
        and step["exit_code"] is None
        and step["stdout"] == ""
        and step["stderr"] == ""
        for stage in body["stages"]
        for step in stage["steps"]
    )


def test_execute_endpoint_enqueues_without_running_inside_fastapi(
    execution_api_harness,
) -> None:
    pipeline, config, _ = execution_api_harness.seed(sample_stages(), "execute")
    created = create_run(execution_api_harness, pipeline.id, config.id).json()

    response = execution_api_harness.client.post(
        f"/api/v1/runs/{created['id']}/execute"
    )

    assert response.status_code == 200
    body = response.json()
    assert execution_api_harness.executor.calls == []
    assert body["status"] == "PENDING"
    queued = execution_api_harness.execution_queue.get_for_run(
        TEST_ORGANIZATION_ID,
        UUID(created["id"]),
    )
    assert queued.status.value == "queued"
    persisted = execution_api_harness.client.get(f"/api/v1/runs/{created['id']}").json()
    assert persisted == body

    stages = execution_api_harness.client.get(
        f"/api/v1/runs/{created['id']}/stages"
    ).json()
    assert [item["stage_definition_id"] for item in stages["items"]] == [
        "quality-whatever",
        "environment-check",
    ]
    step = execution_api_harness.client.get(
        f"/api/v1/runs/{created['id']}/stages/environment-check/steps/python-version"
    ).json()
    assert step["command"] == ["tool", "python-version"]
    assert step["status"] == "PENDING"
    assert step["exit_code"] is None
    assert step["stdout"] == ""
    assert step["started_at"] is None
    assert step["finished_at"] is None


def test_execute_endpoint_does_not_run_configured_failure_in_request_process(
    execution_api_harness,
) -> None:
    pipeline, config, _ = execution_api_harness.seed(sample_stages(), "failure")
    execution_api_harness.executor.failing_step = "python-version"
    created = create_run(execution_api_harness, pipeline.id, config.id).json()

    response = execution_api_harness.client.post(
        f"/api/v1/runs/{created['id']}/execute"
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "PENDING"
    assert execution_api_harness.executor.calls == []
    statuses = {
        stage["stage_definition_id"]: stage["status"] for stage in body["stages"]
    }
    assert statuses == {
        "quality-whatever": "PENDING",
        "environment-check": "PENDING",
    }


def test_execute_endpoint_maps_missing_and_is_idempotent_without_traceback(
    execution_api_harness,
) -> None:
    missing = execution_api_harness.client.post(f"/api/v1/runs/{uuid4()}/execute")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "NOT_FOUND"
    assert "Traceback" not in missing.text

    pipeline, config, _ = execution_api_harness.seed(sample_stages(), "repeat")
    run_id = create_run(execution_api_harness, pipeline.id, config.id).json()["id"]
    assert (
        execution_api_harness.client.post(f"/api/v1/runs/{run_id}/execute").status_code
        == 200
    )
    first = execution_api_harness.execution_queue.get_for_run(
        TEST_ORGANIZATION_ID,
        UUID(run_id),
    )
    repeated = execution_api_harness.client.post(f"/api/v1/runs/{run_id}/execute")
    assert repeated.status_code == 200
    second = execution_api_harness.execution_queue.get_for_run(
        first.organization_id, UUID(run_id)
    )
    assert second.id == first.id
    assert "Traceback" not in repeated.text


def test_queued_execution_has_no_fabricated_logs(
    execution_api_harness,
) -> None:
    pipeline, config, _ = execution_api_harness.seed(sample_stages(), "cursor")
    run_id = create_run(execution_api_harness, pipeline.id, config.id).json()["id"]
    response = execution_api_harness.client.post(f"/api/v1/runs/{run_id}/execute")
    assert response.status_code == 200

    first = execution_api_harness.client.get(
        f"/api/v1/runs/{run_id}/logs", params={"limit": 1}
    )
    assert first.status_code == 200
    first_page = first.json()
    assert first_page == {"entries": [], "next_sequence": 0, "has_more": False}

    assert (
        execution_api_harness.client.get(f"/api/v1/runs/{uuid4()}/logs").status_code
        == 404
    )


def test_retry_failed_stage_creates_run_and_executes_downstream_in_order(
    execution_api_harness,
) -> None:
    stages = (
        StageDefinition("checkout", "Checkout", 0, (command_step("checkout"),)),
        StageDefinition(
            "package",
            "Package",
            1,
            (command_step("package"),),
            ("checkout",),
        ),
        StageDefinition(
            "deploy",
            "Deploy",
            2,
            (command_step("deploy"),),
            ("package",),
        ),
    )
    pipeline, config, _ = execution_api_harness.seed(stages, "stage-retry")
    original_id = UUID(
        create_run(execution_api_harness, pipeline.id, config.id).json()["id"]
    )
    execution_api_harness.executor.failing_step = "package"
    failed = asyncio.run(
        execution_api_harness.container.pipeline_execution.execute(original_id)
    )
    assert failed.status.value == "FAILED"
    assert execution_api_harness.executor.calls == ["checkout", "package"]
    source_marker = execution_api_harness.workspace_root / str(original_id) / "app.py"
    source_marker.write_text("application source", encoding="utf-8")

    response = execution_api_harness.client.post(
        f"/api/v1/runs/{original_id}/stages/package/retry"
    )

    assert response.status_code == 201
    retry = response.json()
    assert retry["id"] != str(original_id)
    assert retry["status"] == "PENDING"
    assert {
        stage["stage_definition_id"]: stage["status"] for stage in retry["stages"]
    } == {"checkout": "SKIPPED", "package": "PENDING", "deploy": "PENDING"}
    queued = execution_api_harness.execution_queue.get_for_run(
        TEST_ORGANIZATION_ID, UUID(retry["id"])
    )
    assert queued.status.value == "queued"
    retry_marker = (
        execution_api_harness.workspace_root / retry["id"] / source_marker.name
    )
    assert retry_marker.read_text(encoding="utf-8") == "application source"

    execution_api_harness.executor.failing_step = None
    execution_api_harness.executor.calls.clear()
    completed = asyncio.run(
        execution_api_harness.container.pipeline_execution.execute(UUID(retry["id"]))
    )
    assert completed.status.value == "PASSED"
    assert execution_api_harness.executor.calls == ["package", "deploy"]


def test_retry_stage_rejects_nonfailed_stage(execution_api_harness) -> None:
    pipeline, config, _ = execution_api_harness.seed(sample_stages(), "retry-guard")
    run_id = create_run(execution_api_harness, pipeline.id, config.id).json()["id"]

    response = execution_api_harness.client.post(
        f"/api/v1/runs/{run_id}/stages/environment-check/retry"
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "CONFLICT"
