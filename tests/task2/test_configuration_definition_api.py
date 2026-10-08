from dataclasses import FrozenInstanceError
from uuid import uuid4

import pytest

from app.core.exceptions import ConflictError
from app.domain.common.errors import DomainValidationError
from app.domain.pipelines.definitions import (
    BuiltInActionReference,
    ResolvedPipelineDefinition,
    StageDefinition,
    StepDefinition,
)
from app.domain.pipelines.models import PipelineDefinitionMode
from tests.task2.conftest import arbitrary_stages, stages_configuration


def test_configuration_create_list_detail_and_immutable_snapshot(harness) -> None:
    seeded = harness.seed_pipeline(suffix="config")
    first = harness.client.get(
        f"/api/v1/pipeline-config-versions/{seeded.config_version_id}"
    )
    assert first.status_code == 200
    original = first.json()

    second = harness.client.post(
        f"/api/v1/pipelines/{seeded.pipeline_id}/config-versions",
        json={
            "configuration": {
                **stages_configuration(arbitrary_stages()),
                "revision": "second",
            },
            "definition_mode": "STANDARD_TEMPLATE",
        },
    )
    assert second.status_code == 201
    assert second.json()["version"] == 2

    page = harness.client.get(
        f"/api/v1/pipelines/{seeded.pipeline_id}/config-versions?offset=0&limit=1"
    ).json()
    assert set(page) == {"items", "offset", "limit", "total"}
    assert (page["offset"], page["limit"], page["total"]) == (0, 1, 2)
    assert page["items"][0]["version"] == 2

    unchanged = harness.client.get(
        f"/api/v1/pipeline-config-versions/{seeded.config_version_id}"
    ).json()
    assert unchanged == original
    domain_config = harness.container.pipeline_configs.get(seeded.config_version_id)
    with pytest.raises(FrozenInstanceError):
        domain_config.version = 99


def test_configuration_duplicate_and_advanced_yaml_errors(harness) -> None:
    seeded = harness.seed_pipeline(suffix="modes")
    duplicate = harness.client.post(
        f"/api/v1/pipelines/{seeded.pipeline_id}/config-versions",
        json={
            "definition_mode": "STANDARD_TEMPLATE",
            "configuration": stages_configuration(arbitrary_stages()),
        },
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "CONFLICT"

    advanced = harness.client.post(
        f"/api/v1/pipelines/{seeded.pipeline_id}/config-versions",
        json={
            "definition_mode": "ADVANCED_DEVOPS_YAML",
            "configuration": {"yaml": "stages: []"},
        },
    )
    assert advanced.status_code == 422
    assert advanced.json()["error"]["code"] == "UNSUPPORTED_OPERATION"


def test_service_canonicalizes_input_without_retaining_mutable_reference(
    harness,
) -> None:
    seeded = harness.seed_pipeline(suffix="canonical")
    configuration = {
        **stages_configuration(arbitrary_stages()),
        "nested": {"value": 1},
    }
    config = harness.container.pipeline_configs.publish(
        seeded.pipeline_id,
        PipelineDefinitionMode.STANDARD_TEMPLATE,
        configuration,
    )
    configuration["nested"]["value"] = 999
    assert '"value":1' in config.canonical_definition
    assert '"value":999' not in config.canonical_definition


def test_resolved_definition_read_preserves_arbitrary_topology(harness) -> None:
    seeded = harness.seed_pipeline(suffix="definition")
    response = harness.client.get(
        f"/api/v1/pipeline-config-versions/{seeded.config_version_id}/resolved-definition"
    )
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == str(seeded.resolved_definition_id)
    assert [stage["stage_id"] for stage in body["stages"]] == [
        "assemble-nebula",
        "observe-aurora",
    ]
    assert body["stages"][1]["depends_on"] == ["assemble-nebula"]
    assert [step["step_id"] for step in body["stages"][0]["steps"]] == [
        "collect-stardust",
        "shape-orbit",
    ]
    assert body["stages"][0]["steps"][1]["depends_on"] == ["collect-stardust"]
    assert body["stages"][0]["steps"][1]["continue_on_error"] is False


def test_resolved_definition_is_not_frontend_authorable(harness) -> None:
    seeded = harness.seed_pipeline(suffix="read-only")
    path = (
        f"/api/v1/pipeline-config-versions/{seeded.config_version_id}"
        "/resolved-definition"
    )
    assert harness.client.get(path).status_code == 200
    assert harness.client.post(path, json={"stages": []}).status_code == 405
    methods = harness.client.get("/openapi.json").json()["paths"][
        path.replace(str(seeded.config_version_id), "{config_version_id}")
    ]
    assert set(methods) == {"get"}


def test_invalid_definition_topologies_are_rejected_before_registration(
    harness,
) -> None:
    seeded = harness.seed_pipeline(suffix="invalid-graphs")
    action = BuiltInActionReference("arbitrary.action", "1")
    step = StepDefinition("same-step", "Same Step", 0, action)

    invalid_stage_factories = (
        lambda: StageDefinition("duplicate-steps", "Duplicate Steps", 0, (step, step)),
        lambda: ResolvedPipelineDefinition(
            seeded.config_version_id,
            "missing-dependency",
            (StageDefinition("lonely", "Lonely", 0, (step,), ("absent",)),),
        ),
        lambda: ResolvedPipelineDefinition(
            seeded.config_version_id,
            "cycle",
            (
                StageDefinition("first", "First", 0, (step,), ("second",)),
                StageDefinition(
                    "second",
                    "Second",
                    1,
                    (StepDefinition("other", "Other", 0, action),),
                    ("first",),
                ),
            ),
        ),
        lambda: ResolvedPipelineDefinition(
            seeded.config_version_id,
            "duplicate-stages",
            (
                StageDefinition("same", "Same", 0, (step,)),
                StageDefinition(
                    "same",
                    "Same Again",
                    1,
                    (StepDefinition("other", "Other", 0, action),),
                ),
            ),
        ),
    )
    for build_invalid in invalid_stage_factories:
        with pytest.raises(DomainValidationError):
            build_invalid()


def test_resolved_definition_registration_is_immutable_and_unique(harness) -> None:
    seeded = harness.seed_pipeline(suffix="unique-definition")
    definition = harness.container.pipeline_configs.get_resolved_definition(
        seeded.config_version_id
    )
    with pytest.raises(FrozenInstanceError):
        definition.content_hash = "changed"
    with pytest.raises(ConflictError):
        harness.container.pipeline_configs.register_resolved_definition(definition)


def test_missing_configuration_returns_not_found_and_published_definition_exists(
    harness,
) -> None:
    missing = harness.client.get(f"/api/v1/pipeline-config-versions/{uuid4()}")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "NOT_FOUND"

    seeded = harness.seed_pipeline(suffix="missing-definition")
    definition = harness.client.get(
        f"/api/v1/pipeline-config-versions/{seeded.config_version_id}/resolved-definition"
    )
    assert definition.status_code == 200
    assert definition.json()["id"] == str(seeded.resolved_definition_id)
