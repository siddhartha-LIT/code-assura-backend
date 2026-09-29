from copy import deepcopy
from uuid import UUID

import pytest


def step(
    step_id="one-step",
    order=0,
    depends_on=None,
    operation=None,
):
    return {
        "id": step_id,
        "name": f"Name {step_id}",
        "order": order,
        "depends_on": depends_on or [],
        "operation": operation
        or {"type": "command", "argv": ["python", "--version"]},
    }


def stage(
    stage_id="one-stage",
    order=0,
    depends_on=None,
    steps=None,
):
    return {
        "id": stage_id,
        "name": f"Name {stage_id}",
        "order": order,
        "depends_on": depends_on or [],
        "steps": steps or [step()],
    }


def configuration(*stages):
    return {"stages": list(stages) if stages else [stage()]}


def without(config, *path):
    result = deepcopy(config)
    current = result
    for key in path[:-1]:
        current = current[key]
    del current[path[-1]]
    return result


INVALID_CONFIGURATIONS = [
    ("stages-missing", {}),
    ("stages-empty", {"stages": []}),
    ("stage-id-missing", without(configuration(), "stages", 0, "id")),
    (
        "stage-id-blank",
        configuration(stage(stage_id="   ")),
    ),
    (
        "stage-id-duplicate",
        configuration(stage("same", 0), stage("same", 1)),
    ),
    (
        "stage-order-duplicate",
        configuration(stage("first", 0), stage("second", 0)),
    ),
    (
        "stage-dependency-missing",
        configuration(stage("first", 0, ["absent"])),
    ),
    (
        "stage-self-dependency",
        configuration(stage("first", 0, ["first"])),
    ),
    (
        "stage-cycle",
        configuration(
            stage("first", 0, ["second"]),
            stage("second", 1, ["first"]),
        ),
    ),
    (
        "steps-missing",
        without(configuration(), "stages", 0, "steps"),
    ),
    (
        "steps-empty",
        {"stages": [{"id": "first", "name": "First", "order": 0, "steps": []}]},
    ),
    (
        "step-id-missing",
        without(configuration(), "stages", 0, "steps", 0, "id"),
    ),
    (
        "step-id-blank",
        configuration(stage(steps=[step(step_id="  ")])),
    ),
    (
        "step-id-duplicate",
        configuration(stage(steps=[step("same", 0), step("same", 1)])),
    ),
    (
        "step-order-duplicate",
        configuration(stage(steps=[step("first", 0), step("second", 0)])),
    ),
    (
        "step-dependency-missing",
        configuration(stage(steps=[step("first", 0, ["absent"])])),
    ),
    (
        "step-self-dependency",
        configuration(stage(steps=[step("first", 0, ["first"])])),
    ),
    (
        "step-cycle",
        configuration(
            stage(
                steps=[
                    step("first", 0, ["second"]),
                    step("second", 1, ["first"]),
                ]
            )
        ),
    ),
    (
        "operation-missing",
        without(configuration(), "stages", 0, "steps", 0, "operation"),
    ),
    (
        "operation-type-missing",
        configuration(stage(steps=[step(operation={"argv": ["python"]})])),
    ),
    (
        "operation-unsupported",
        configuration(
            stage(
                steps=[
                    step(operation={"type": "built-in", "argv": ["python"]})
                ]
            )
        ),
    ),
    (
        "argv-missing",
        configuration(stage(steps=[step(operation={"type": "command"})])),
    ),
    (
        "argv-empty",
        configuration(
            stage(steps=[step(operation={"type": "command", "argv": []})])
        ),
    ),
    (
        "argv-invalid-entry",
        configuration(
            stage(
                steps=[
                    step(operation={"type": "command", "argv": ["python", 7]})
                ]
            )
        ),
    ),
    (
        "timeout-non-positive",
        configuration(
            stage(
                steps=[
                    step(
                        operation={
                            "type": "command",
                            "argv": ["python"],
                            "timeout_seconds": 0,
                        }
                    )
                ]
            )
        ),
    ),
    (
        "timeout-wrong-type",
        configuration(
            stage(
                steps=[
                    step(
                        operation={
                            "type": "command",
                            "argv": ["python"],
                            "timeout_seconds": "30",
                        }
                    )
                ]
            )
        ),
    ),
    (
        "working-directory-wrong-type",
        configuration(
            stage(
                steps=[
                    step(
                        operation={
                            "type": "command",
                            "argv": ["python"],
                            "working_directory": 42,
                        }
                    )
                ]
            )
        ),
    ),
]


@pytest.mark.parametrize(
    ("case_name", "invalid_configuration"),
    INVALID_CONFIGURATIONS,
    ids=[item[0] for item in INVALID_CONFIGURATIONS],
)
def test_invalid_standard_template_is_rejected_before_activation(
    task4_harness, case_name, invalid_configuration
) -> None:
    seed = task4_harness.create_pipeline(case_name)

    response = task4_harness.publish(seed, invalid_configuration)

    assert response.status_code == 422
    expected_code = (
        "VALIDATION_ERROR"
        if case_name == "stages-missing"
        else "DOMAIN_VALIDATION_ERROR"
    )
    assert response.json()["error"]["code"] == expected_code
    assert "traceback" not in response.text.casefold()
    pipeline = task4_harness.container.pipelines.get(UUID(seed.pipeline_id))
    assert pipeline.current_config_version_id is None
    page = task4_harness.client.get(
        f"/api/v1/pipelines/{seed.pipeline_id}/config-versions"
    ).json()
    assert page["total"] == 0
