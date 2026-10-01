from uuid import uuid4

import pytest
from app.application.errors import ConflictError, EntityNotFoundError


def test_application_services_enforce_parent_relationships_and_conflicts(
    harness,
) -> None:
    project = harness.container.projects.create("Services", "Direct service test")
    repository = harness.container.repositories.create(
        project.id,
        "generic-scm",
        "service-repo",
        "team/service-repo",
        "trunk",
    )
    pipeline = harness.container.pipelines.create(
        repository.id, "Service Pipeline", "Direct"
    )
    assert harness.container.projects.get(project.id) is project
    assert harness.container.repositories.get(repository.id) is repository
    assert harness.container.pipelines.get(pipeline.id) is pipeline

    with pytest.raises(ConflictError):
        harness.container.repositories.create(
            project.id,
            "GENERIC-SCM",
            "SERVICE-REPO",
            "team/duplicate",
            "trunk",
        )
    with pytest.raises(EntityNotFoundError):
        harness.container.pipelines.create(uuid4(), "Orphan")


def test_run_service_materializes_definition_without_fixed_stage_catalog(
    harness,
) -> None:
    seeded = harness.seed_pipeline(suffix="service-run")
    run = harness.container.pipeline_runs.create(
        seeded.pipeline_id,
        seeded.config_version_id,
        source_commit="123abc",
        source_branch="unusual-branch",
        trigger_type="Custom metadata",
        triggered_by="service-test",
    )
    assert run.config_version.id == seeded.config_version_id
    assert run.resolved_definition.id == seeded.resolved_definition_id
    assert [stage.stage_definition_id for stage in run.stages] == [
        "assemble-nebula",
        "observe-aurora",
    ]
    assert [step.step_definition_id for step in run.stages[0].steps] == [
        "collect-stardust",
        "shape-orbit",
    ]
    assert run.source_branch == "unusual-branch"
    assert run.trigger_type == "Custom metadata"
    assert run.triggered_by == "service-test"
