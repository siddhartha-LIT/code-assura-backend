from collections.abc import Callable
from dataclasses import FrozenInstanceError, replace
from uuid import uuid4

import pytest

from app.domain.common.errors import DomainValidationError
from app.domain.pipelines.models import Pipeline
from app.domain.projects.models import Project
from app.domain.runs.models import PipelineRun


def test_project_pipeline_relationship_uses_stable_ids() -> None:
    project = Project(name="Inventory")
    pipeline = Pipeline(project_id=project.id, name="Inventory CI")

    assert pipeline.project_id == project.id


def test_run_permanently_references_immutable_config_and_definition(
    run_factory: Callable[..., PipelineRun],
) -> None:
    run = run_factory(source_commit="deadbeef")

    assert run.resolved_definition.config_version_id == run.config_version.id
    assert run.source_commit == "deadbeef"

    with pytest.raises(FrozenInstanceError):
        run.config_version.version = 2  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        run.resolved_definition.content_hash = "changed"  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        run.source_commit = "different"  # type: ignore[misc]


def test_run_rejects_definition_for_another_config_version(
    run_factory: Callable[..., PipelineRun],
) -> None:
    run = run_factory()
    mismatched_definition = replace(run.resolved_definition, config_version_id=uuid4())

    with pytest.raises(
        DomainValidationError,
        match="resolved definition must reference the run configuration version",
    ):
        replace(run, resolved_definition=mismatched_definition)
