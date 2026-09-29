from dataclasses import FrozenInstanceError
from uuid import UUID

import pytest

from tests.task4.conftest import valid_configuration


def test_standard_template_automatically_resolves_stores_and_reads_topology(
    task4_harness,
) -> None:
    seed = task4_harness.create_pipeline("auto")

    published = task4_harness.publish(seed, valid_configuration())

    assert published.status_code == 201
    config_id = published.json()["id"]
    response = task4_harness.client.get(
        f"/api/v1/pipeline-config-versions/{config_id}/resolved-definition"
    )
    assert response.status_code == 200
    body = response.json()
    assert body["config_version_id"] == config_id
    assert [stage["stage_id"] for stage in body["stages"]] == [
        "manager-demo-whatever",
        "banana-validation",
    ]
    assert [stage["name"] for stage in body["stages"]] == [
        "Manager Demo Whatever",
        "Banana Validation",
    ]
    by_id = {stage["stage_id"]: stage for stage in body["stages"]}
    assert by_id["manager-demo-whatever"]["depends_on"] == [
        "banana-validation"
    ]
    assert [
        step["step_id"] for step in by_id["banana-validation"]["steps"]
    ] == ["dependent-random-check", "random-python-check"]
    assert by_id["banana-validation"]["steps"][0]["depends_on"] == [
        "random-python-check"
    ]

    stored = task4_harness.container.pipeline_configs.get_resolved_definition(
        UUID(config_id)
    )
    assert str(stored.id) == body["id"]


def test_branching_stage_topology_is_preserved(task4_harness) -> None:
    seed = task4_harness.create_pipeline("branch")
    operation = {
        "type": "command",
        "argv": ["python", "-c", "print('branch')"],
    }
    configuration = {
        "stages": [
            {
                "id": "root-anything",
                "name": "Root Anything",
                "order": 9,
                "steps": [
                    {
                        "id": "root-step",
                        "name": "Root Step",
                        "order": 0,
                        "operation": operation,
                    }
                ],
            },
            {
                "id": "left-banana",
                "name": "Left Banana",
                "order": 1,
                "depends_on": ["root-anything"],
                "steps": [
                    {
                        "id": "left-step",
                        "name": "Left Step",
                        "order": 0,
                        "operation": operation,
                    }
                ],
            },
            {
                "id": "right-cactus",
                "name": "Right Cactus",
                "order": 2,
                "depends_on": ["root-anything"],
                "steps": [
                    {
                        "id": "right-step",
                        "name": "Right Step",
                        "order": 0,
                        "operation": operation,
                    }
                ],
            },
        ]
    }

    config = task4_harness.publish(seed, configuration).json()
    resolved = task4_harness.client.get(
        f"/api/v1/pipeline-config-versions/{config['id']}/resolved-definition"
    ).json()
    dependencies = {
        stage["stage_id"]: stage["depends_on"] for stage in resolved["stages"]
    }
    assert dependencies == {
        "left-banana": ["root-anything"],
        "right-cactus": ["root-anything"],
        "root-anything": [],
    }


def test_configuration_and_resolved_definition_are_immutable(task4_harness) -> None:
    seed = task4_harness.create_pipeline("immutable")
    configuration = valid_configuration()
    published = task4_harness.publish(seed, configuration).json()
    configuration["stages"][0]["name"] = "mutated by caller"

    config = task4_harness.container.pipeline_configs.get(UUID(published["id"]))
    definition = task4_harness.container.pipeline_configs.get_resolved_definition(
        config.id
    )
    assert "mutated by caller" not in config.canonical_definition
    assert definition.stage("banana-validation").name == "Banana Validation"
    with pytest.raises(FrozenInstanceError):
        config.version = 999
    with pytest.raises(FrozenInstanceError):
        definition.content_hash = "changed"


def test_duplicate_config_and_advanced_yaml_contracts_remain_unchanged(
    task4_harness,
) -> None:
    seed = task4_harness.create_pipeline("contracts")
    configuration = valid_configuration()
    assert task4_harness.publish(seed, configuration).status_code == 201

    duplicate = task4_harness.publish(seed, configuration)
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "CONFLICT"

    advanced = task4_harness.client.post(
        f"/api/v1/pipelines/{seed.pipeline_id}/config-versions",
        json={
            "definition_mode": "ADVANCED_DEVOPS_YAML",
            "configuration": {"yaml": "stages: []"},
        },
    )
    assert advanced.status_code == 422
    assert advanced.json()["error"]["code"] == "UNSUPPORTED_OPERATION"


def test_resolved_definition_has_read_only_public_api(task4_harness) -> None:
    seed = task4_harness.create_pipeline("read-only")
    config = task4_harness.publish(seed, valid_configuration()).json()
    path = (
        f"/api/v1/pipeline-config-versions/{config['id']}/resolved-definition"
    )

    assert task4_harness.client.get(path).status_code == 200
    assert task4_harness.client.post(path, json={"stages": []}).status_code == 405
    openapi_path = (
        "/api/v1/pipeline-config-versions/"
        "{config_version_id}/resolved-definition"
    )
    methods = task4_harness.client.get("/openapi.json").json()["paths"][
        openapi_path
    ]
    assert set(methods) == {"get"}
