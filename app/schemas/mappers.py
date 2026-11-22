import json

import yaml

from app.domain.pipelines.definitions import (
    BuiltInActionReference,
    ContainerCommand,
    ControlledCommand,
    ResolvedPipelineDefinition,
    StageDefinition,
    StepDefinition,
)
from app.domain.pipelines.models import Pipeline, PipelineConfigVersion
from app.domain.projects.models import Project
from app.domain.runs.models import PipelineRun, StageRun, StepRun
from app.domain.runs.status import TERMINAL_STATUSES, ExecutionStatus
from app.schemas.pipelines import (
    BuiltInActionResponse,
    ContainerCommandResponse,
    ControlledCommandResponse,
    GroupDefinitionResponse,
    PipelineConfigVersionResponse,
    PipelineDetailResponse,
    PipelineRetentionPolicyResponse,
    PipelineSummaryResponse,
    ResolvedPipelineDefinitionResponse,
    StageDefinitionResponse,
    StepDefinitionResponse,
)
from app.schemas.projects import (
    ProjectDetailResponse,
    ProjectSummaryResponse,
)
from app.schemas.runs import (
    PipelineRunDetailResponse,
    PipelineRunSummaryResponse,
    RunCountersResponse,
    StageCountersResponse,
    StageRunDetailResponse,
    StageRunSummaryResponse,
    StepRunResponse,
)
from app.services.execution.security import (
    SecretRedactor,
    classify_log_level,
    normalize_log_display,
)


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


def pipeline_summary(pipeline: Pipeline) -> PipelineSummaryResponse:
    return PipelineSummaryResponse(
        id=pipeline.id,
        project_id=pipeline.project_id,
        name=pipeline.name,
        description=pipeline.description,
        current_config_version_id=pipeline.current_config_version_id,
        retention_policy=PipelineRetentionPolicyResponse(
            enabled=pipeline.retention_policy.enabled,
            keep_days=pipeline.retention_policy.keep_days,
            keep_last_runs=pipeline.retention_policy.keep_last_runs,
            log_retention_days=pipeline.retention_policy.log_retention_days,
            artifact_retention_days=pipeline.retention_policy.artifact_retention_days,
        ),
        created_at=pipeline.created_at,
    )


def pipeline_detail(pipeline: Pipeline) -> PipelineDetailResponse:
    return PipelineDetailResponse(**pipeline_summary(pipeline).model_dump())


def pipeline_config(config: PipelineConfigVersion) -> PipelineConfigVersionResponse:
    configuration = (
        yaml.safe_load(config.canonical_definition)
        if config.definition_mode.value == "ADVANCED_DEVOPS_YAML"
        else json.loads(config.canonical_definition)
    )
    return PipelineConfigVersionResponse(
        id=config.id,
        pipeline_id=config.pipeline_id,
        version=config.version,
        definition_mode=config.definition_mode,
        configuration=configuration,
        content_hash=config.content_hash,
        schema_version=config.schema_version,
        created_at=config.created_at,
    )


def _step_definition(step: StepDefinition) -> StepDefinitionResponse:
    operation: (
        BuiltInActionResponse | ControlledCommandResponse | ContainerCommandResponse
    )
    if isinstance(step.operation, BuiltInActionReference):
        operation = BuiltInActionResponse(
            action_name=step.operation.action_name,
            action_version=step.operation.action_version,
            inputs=dict(step.operation.inputs),
        )
    elif isinstance(step.operation, ContainerCommand):
        operation = ContainerCommandResponse(
            image=step.operation.image,
            argv=list(step.operation.argv),
            working_directory=step.operation.working_directory,
            timeout_seconds=step.operation.timeout_seconds,
            mount_docker_socket=step.operation.mount_docker_socket,
            shared_cache=step.operation.shared_cache,
            environment_names=[name for name, _value in step.operation.environment],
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
        continue_on_error=step.continue_on_error,
        if_files_all=list(step.if_files_all),
        if_files_none=list(step.if_files_none),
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
        group_id=stage.group_id,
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
        groups=[
            GroupDefinitionResponse(
                group_id=group.group_id,
                name=group.name,
                order=group.order,
                depends_on=list(group.depends_on),
                stages=[_stage_definition(stage) for stage in group.stages],
            )
            for group in sorted(definition.groups, key=lambda value: value.order)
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
    container = (
        step_definition.operation
        if isinstance(step_definition.operation, ContainerCommand)
        else None
    )
    redactor = SecretRedactor()
    stdout = redactor.redact(step_run.stdout)
    stderr = redactor.redact(step_run.stderr)
    ordered_content = (
        [
            ("stdout", redactor.redact(step_run.legacy_stdout)),
            ("stderr", redactor.redact(step_run.legacy_stderr)),
        ]
        + [
            (entry.stream, redactor.redact(entry.content))
            for entry in step_run.log_entries
        ]
        if step_run.log_entries
        else [("stdout", stdout), ("stderr", stderr)]
    )
    log_entries = [
        {
            "stream": stream,
            "level": classify_log_level(message, stream),
            "message": normalize_log_display(message),
        }
        for stream, content in ordered_content
        for message in content.splitlines()
        if message
    ]
    # The current UI maps stdout to INFO and stderr to ERROR. Preserve the
    # original stream in log_entries, while projecting the compatibility
    # fields by semantic severity so normal stderr is not painted as an error
    # and real failures written to stdout are not painted as INFO.
    display_stdout = "".join(
        f"{entry['message']}\n"
        for entry in log_entries
        if entry["level"] not in {"ERROR", "FATAL"}
    )
    display_stderr = "".join(
        f"{entry['message']}\n"
        for entry in log_entries
        if entry["level"] in {"ERROR", "FATAL"}
    )
    return StepRunResponse(
        id=step_run.id,
        stage_run_id=step_run.stage_run_id,
        step_definition_id=step_run.step_definition_id,
        name=step_definition.name,
        order=step_definition.order,
        depends_on=list(step_definition.depends_on),
        continue_on_error=step_definition.continue_on_error,
        status=step_run.status,
        command=list((command or container).argv) if command or container else None,
        image=container.image if container else None,
        working_directory=(
            (command or container).working_directory if command or container else None
        ),
        timeout_seconds=(
            (command or container).timeout_seconds if command or container else None
        ),
        started_at=step_run.started_at,
        finished_at=step_run.finished_at,
        duration_seconds=step_run.duration_seconds,
        exit_code=step_run.exit_code,
        stdout=display_stdout,
        stderr=display_stderr,
        log_entries=log_entries,
        logs_truncated=step_run.logs_truncated,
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
        started_at=stage_run.started_at,
        finished_at=stage_run.finished_at,
        duration_seconds=stage_run.duration_seconds,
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
        repository_id=run.repository_id,
        trigger_type=run.trigger_type,
        run_mode=(
            "validation_only"
            if run.trigger_type == "MANUAL_VALIDATION"
            else "full_ci"
            if run.trigger_type == "MANUAL"
            else "full_cicd"
            if run.trigger_type == "MANUAL_CICD"
            else None
        ),
        triggered_by=run.triggered_by,
        commit_author=run.commit_author,
        commit_message=run.commit_message,
        commit_timestamp=run.commit_timestamp,
        pull_request_number=run.pull_request_number,
        runtime_outputs=run.output_values(),
        status=run.status,
        started_at=run.started_at,
        finished_at=run.finished_at,
        duration_seconds=run.duration_seconds,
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
