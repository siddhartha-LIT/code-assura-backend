import json

from app.api.schemas.pipelines import (
    BuiltInActionResponse,
    ControlledCommandResponse,
    PipelineConfigVersionResponse,
    PipelineDetailResponse,
    PipelineSummaryResponse,
    ResolvedPipelineDefinitionResponse,
    StageDefinitionResponse,
    StepDefinitionResponse,
)
from app.api.schemas.projects import ProjectDetailResponse, ProjectSummaryResponse
from app.api.schemas.repositories import (
    RepositoryDetailResponse,
    RepositorySummaryResponse,
)
from app.api.schemas.runs import (
    PipelineRunDetailResponse,
    PipelineRunSummaryResponse,
    RunCountersResponse,
    StageCountersResponse,
    StageRunDetailResponse,
    StageRunSummaryResponse,
    StepRunResponse,
)
from app.domain.pipelines.definitions import (
    BuiltInActionReference,
    ControlledCommand,
    ResolvedPipelineDefinition,
    StageDefinition,
    StepDefinition,
)
from app.domain.pipelines.models import Pipeline, PipelineConfigVersion
from app.domain.projects.models import Project
from app.domain.repositories.models import Repository
from app.domain.runs.models import PipelineRun, StageRun, StepRun
from app.domain.runs.status import TERMINAL_STATUSES, ExecutionStatus


def project_summary(project: Project) -> ProjectSummaryResponse:
    return ProjectSummaryResponse(
        id=project.id,
        name=project.name,
        description=project.description,
        status=project.status,
        created_at=project.created_at,
    )


def project_detail(project: Project) -> ProjectDetailResponse:
    return ProjectDetailResponse(**project_summary(project).model_dump())


def repository_summary(repository: Repository) -> RepositorySummaryResponse:
    return RepositorySummaryResponse(
        id=repository.id,
        pipeline_id=repository.pipeline_id,
        provider=repository.provider,
        external_id=repository.external_id,
        full_name=repository.full_name,
        default_branch=repository.default_branch,
        repository_url=repository.repository_url,
        credential_id=repository.credential_id,
        description=repository.description,
        created_at=repository.created_at,
    )


def repository_detail(repository: Repository) -> RepositoryDetailResponse:
    return RepositoryDetailResponse(**repository_summary(repository).model_dump())


def pipeline_summary(pipeline: Pipeline) -> PipelineSummaryResponse:
    return PipelineSummaryResponse(
        id=pipeline.id,
        project_id=pipeline.project_id,
        name=pipeline.name,
        description=pipeline.description,
        current_config_version_id=pipeline.current_config_version_id,
        created_at=pipeline.created_at,
    )


def pipeline_detail(pipeline: Pipeline) -> PipelineDetailResponse:
    return PipelineDetailResponse(**pipeline_summary(pipeline).model_dump())


def pipeline_config(config: PipelineConfigVersion) -> PipelineConfigVersionResponse:
    return PipelineConfigVersionResponse(
        id=config.id,
        pipeline_id=config.pipeline_id,
        version=config.version,
        definition_mode=config.definition_mode,
        configuration=json.loads(config.canonical_definition),
        content_hash=config.content_hash,
        schema_version=config.schema_version,
        created_at=config.created_at,
    )


def _step_definition(step: StepDefinition) -> StepDefinitionResponse:
    operation: BuiltInActionResponse | ControlledCommandResponse
    if isinstance(step.operation, BuiltInActionReference):
        operation = BuiltInActionResponse(
            action_name=step.operation.action_name,
            action_version=step.operation.action_version,
        )
    else:
        operation = ControlledCommandResponse(
            argv=list(step.operation.argv),
            working_directory=step.operation.working_directory,
            timeout_seconds=step.operation.timeout_seconds,
        )
    return StepDefinitionResponse(
        step_id=step.step_id,
        name=step.name,
        order=step.order,
        depends_on=list(step.depends_on),
        operation=operation,
    )


def _stage_definition(stage: StageDefinition) -> StageDefinitionResponse:
    return StageDefinitionResponse(
        stage_id=stage.stage_id,
        name=stage.name,
        order=stage.order,
        depends_on=list(stage.depends_on),
        steps=[
            _step_definition(item)
            for item in sorted(stage.steps, key=lambda value: value.order)
        ],
    )


def resolved_definition(
    definition: ResolvedPipelineDefinition,
) -> ResolvedPipelineDefinitionResponse:
    return ResolvedPipelineDefinitionResponse(
        id=definition.id,
        config_version_id=definition.config_version_id,
        content_hash=definition.content_hash,
        schema_version=definition.schema_version,
        stages=[
            _stage_definition(item)
            for item in sorted(definition.stages, key=lambda value: value.order)
        ],
    )


def _stage_counters(stage: StageRun) -> StageCountersResponse:
    statuses = [step.status for step in stage.steps]
    return StageCountersResponse(
        total_steps=len(statuses),
        completed_steps=sum(status in TERMINAL_STATUSES for status in statuses),
        failed_steps=statuses.count(ExecutionStatus.FAILED),
        blocked_steps=statuses.count(ExecutionStatus.BLOCKED),
        running_steps=statuses.count(ExecutionStatus.RUNNING),
    )


def _run_counters(run: PipelineRun) -> RunCountersResponse:
    stage_statuses = [stage.status for stage in run.stages]
    step_statuses = [step.status for stage in run.stages for step in stage.steps]
    return RunCountersResponse(
        total_stages=len(stage_statuses),
        completed_stages=sum(status in TERMINAL_STATUSES for status in stage_statuses),
        failed_stages=stage_statuses.count(ExecutionStatus.FAILED),
        blocked_stages=stage_statuses.count(ExecutionStatus.BLOCKED),
        running_stages=stage_statuses.count(ExecutionStatus.RUNNING),
        total_steps=len(step_statuses),
        completed_steps=sum(status in TERMINAL_STATUSES for status in step_statuses),
        failed_steps=step_statuses.count(ExecutionStatus.FAILED),
        blocked_steps=step_statuses.count(ExecutionStatus.BLOCKED),
        running_steps=step_statuses.count(ExecutionStatus.RUNNING),
    )


def _step_run(step_run: StepRun, step_definition: StepDefinition) -> StepRunResponse:
    command = (
        step_definition.operation
        if isinstance(step_definition.operation, ControlledCommand)
        else None
    )
    return StepRunResponse(
        id=step_run.id,
        stage_run_id=step_run.stage_run_id,
        step_definition_id=step_run.step_definition_id,
        name=step_definition.name,
        order=step_definition.order,
        depends_on=list(step_definition.depends_on),
        status=step_run.status,
        command=list(command.argv) if command else None,
        working_directory=command.working_directory if command else None,
        timeout_seconds=command.timeout_seconds if command else None,
        started_at=step_run.started_at,
        finished_at=step_run.finished_at,
        duration_seconds=step_run.duration_seconds,
        exit_code=step_run.exit_code,
        stdout=step_run.stdout,
        stderr=step_run.stderr,
    )


def stage_run_detail(run: PipelineRun, stage_run: StageRun) -> StageRunDetailResponse:
    definition = run.resolved_definition.stage(stage_run.stage_definition_id)
    step_runs = {item.step_definition_id: item for item in stage_run.steps}
    steps = [
        _step_run(step_runs[item.step_id], item)
        for item in sorted(definition.steps, key=lambda value: value.order)
    ]
    return StageRunDetailResponse(
        id=stage_run.id,
        pipeline_run_id=stage_run.pipeline_run_id,
        stage_definition_id=stage_run.stage_definition_id,
        name=definition.name,
        order=definition.order,
        depends_on=list(definition.depends_on),
        status=stage_run.status,
        counters=_stage_counters(stage_run),
        steps=steps,
    )


def stage_run_summary(run: PipelineRun, stage_run: StageRun) -> StageRunSummaryResponse:
    detail = stage_run_detail(run, stage_run)
    return StageRunSummaryResponse(**detail.model_dump(exclude={"steps"}))


def step_run_detail(
    run: PipelineRun, stage_run: StageRun, step_run: StepRun
) -> StepRunResponse:
    stage_definition = run.resolved_definition.stage(stage_run.stage_definition_id)
    definition = next(
        item
        for item in stage_definition.steps
        if item.step_id == step_run.step_definition_id
    )
    return _step_run(step_run, definition)


def pipeline_run_summary(run: PipelineRun) -> PipelineRunSummaryResponse:
    return PipelineRunSummaryResponse(
        id=run.id,
        pipeline_id=run.pipeline_id,
        config_version_id=run.config_version.id,
        resolved_definition_id=run.resolved_definition.id,
        source_commit=run.source_commit,
        source_branch=run.source_branch,
        trigger_type=run.trigger_type,
        triggered_by=run.triggered_by,
        status=run.status,
        created_at=run.created_at,
        counters=_run_counters(run),
    )


def pipeline_run_detail(run: PipelineRun) -> PipelineRunDetailResponse:
    stages = sorted(
        run.stages,
        key=lambda item: run.resolved_definition.stage(item.stage_definition_id).order,
    )
    return PipelineRunDetailResponse(
        **pipeline_run_summary(run).model_dump(),
        stages=[stage_run_detail(run, item) for item in stages],
    )
