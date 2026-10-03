import sys

from tests.task4.conftest import valid_configuration


def test_normal_api_flow_auto_resolves_then_executes_real_commands(
    task4_harness,
) -> None:
    seed = task4_harness.create_pipeline("real-e2e")

    published = task4_harness.publish(seed, valid_configuration())
    assert published.status_code == 201
    config_id = published.json()["id"]

    resolved = task4_harness.client.get(
        f"/api/v1/pipeline-config-versions/{config_id}/resolved-definition"
    )
    assert resolved.status_code == 200
    definition_id = resolved.json()["id"]

    created = task4_harness.client.post(
        f"/api/v1/pipelines/{seed.pipeline_id}/runs",
        json={
            "config_version_id": config_id,
            "source_branch": "task4/real-demo",
            "trigger_type": "Manual",
            "triggered_by": "task4-test",
        },
    )
    assert created.status_code == 201
    pending = created.json()
    assert pending["status"] == "PENDING"
    assert pending["resolved_definition_id"] == definition_id
    assert all(
        step["started_at"] is None
        for stage in pending["stages"]
        for step in stage["steps"]
    )

    executed = task4_harness.client.post(f"/api/v1/runs/{pending['id']}/execute")
    assert executed.status_code == 200
    completed = executed.json()
    assert completed["status"] == "PASSED"
    assert completed["counters"]["completed_stages"] == 2
    assert completed["counters"]["completed_steps"] == 3

    stages = {stage["stage_definition_id"]: stage for stage in completed["stages"]}
    assert set(stages) == {"banana-validation", "manager-demo-whatever"}
    assert all(stage["status"] == "PASSED" for stage in stages.values())
    steps = {
        step["step_definition_id"]: step
        for stage in stages.values()
        for step in stage["steps"]
    }
    assert set(steps) == {
        "random-python-check",
        "dependent-random-check",
        "execution-proof",
    }
    assert all(step["status"] == "PASSED" for step in steps.values())
    assert all(step["exit_code"] == 0 for step in steps.values())
    assert all(step["started_at"] for step in steps.values())
    assert all(step["finished_at"] for step in steps.values())
    assert all(step["duration_seconds"] >= 0 for step in steps.values())
    expected = f"Python {sys.version_info.major}.{sys.version_info.minor}"
    assert expected in steps["random-python-check"]["stdout"]
    assert steps["execution-proof"]["stdout"].strip() == "real pipeline works"
    assert all(step["stderr"] == "" for step in steps.values())

    persisted = task4_harness.client.get(f"/api/v1/runs/{pending['id']}").json()
    assert persisted == completed
