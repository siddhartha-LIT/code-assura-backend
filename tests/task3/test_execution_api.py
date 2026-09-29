from uuid import uuid4

from app.domain.pipelines.definitions import StageDefinition
from tests.task3.conftest import command_step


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


def test_execute_endpoint_invokes_executor_persists_results_and_updates_counters(
    execution_api_harness,
) -> None:
    pipeline, config, _ = execution_api_harness.seed(sample_stages(), "execute")
    created = create_run(execution_api_harness, pipeline.id, config.id).json()

    response = execution_api_harness.client.post(
        f"/api/v1/runs/{created['id']}/execute"
    )

    assert response.status_code == 200
    body = response.json()
    assert execution_api_harness.executor.calls == [
        "python-version",
        "prove-real-execution",
    ]
    assert body["status"] == "PASSED"
    assert body["counters"] == {
        "total_stages": 2,
        "completed_stages": 2,
        "failed_stages": 0,
        "blocked_stages": 0,
        "running_stages": 0,
        "total_steps": 2,
        "completed_steps": 2,
        "failed_steps": 0,
        "blocked_steps": 0,
        "running_steps": 0,
    }
    persisted = execution_api_harness.client.get(
        f"/api/v1/runs/{created['id']}"
    ).json()
    assert persisted == body

    stages = execution_api_harness.client.get(
        f"/api/v1/runs/{created['id']}/stages"
    ).json()
    assert [item["stage_definition_id"] for item in stages["items"]] == [
        "quality-whatever",
        "environment-check",
    ]
    step = execution_api_harness.client.get(
        f"/api/v1/runs/{created['id']}/stages/"
        "environment-check/steps/python-version"
    ).json()
    assert step["command"] == ["tool", "python-version"]
    assert step["status"] == "PASSED"
    assert step["exit_code"] == 0
    assert step["stdout"] == "completed python-version\n"
    assert step["started_at"] is not None
    assert step["finished_at"] is not None
    assert step["duration_seconds"] >= 0


def test_execute_endpoint_returns_failed_run_and_blocked_downstream(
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
    assert body["status"] == "FAILED"
    assert body["counters"]["failed_stages"] == 1
    assert body["counters"]["blocked_stages"] == 1
    assert body["counters"]["failed_steps"] == 1
    assert body["counters"]["blocked_steps"] == 1
    statuses = {
        stage["stage_definition_id"]: stage["status"] for stage in body["stages"]
    }
    assert statuses == {
        "quality-whatever": "BLOCKED",
        "environment-check": "FAILED",
    }


def test_execute_endpoint_maps_missing_and_illegal_state_without_traceback(
    execution_api_harness,
) -> None:
    missing = execution_api_harness.client.post(f"/api/v1/runs/{uuid4()}/execute")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "NOT_FOUND"
    assert "Traceback" not in missing.text

    pipeline, config, _ = execution_api_harness.seed(sample_stages(), "repeat")
    run_id = create_run(execution_api_harness, pipeline.id, config.id).json()["id"]
    assert execution_api_harness.client.post(
        f"/api/v1/runs/{run_id}/execute"
    ).status_code == 200
    repeated = execution_api_harness.client.post(
        f"/api/v1/runs/{run_id}/execute"
    )
    assert repeated.status_code == 409
    assert repeated.json()["error"]["code"] == "ILLEGAL_STATE_TRANSITION"
    assert "Traceback" not in repeated.text
