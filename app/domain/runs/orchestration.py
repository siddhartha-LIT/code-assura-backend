from dataclasses import replace

from app.domain.common.errors import DomainValidationError
from app.domain.runs.models import PipelineRun, StageRun, StepRun
from app.domain.runs.state_machine import can_transition, transition
from app.domain.runs.status import (
    SUCCESSFUL_TERMINAL_STATUSES,
    TERMINAL_STATUSES,
    ExecutionStatus,
)


def _step(stage: StageRun, step_definition_id: str) -> StepRun:
    for step_run in stage.steps:
        if step_run.step_definition_id == step_definition_id:
            return step_run
    raise DomainValidationError(f"unknown step run: {step_definition_id}")


def _replace_step(
    run: PipelineRun,
    stage_definition_id: str,
    step_definition_id: str,
    target: ExecutionStatus,
) -> tuple[PipelineRun, StageRun]:
    stage = run.stage(stage_definition_id)
    updated_step = transition(_step(stage, step_definition_id), target)
    updated_stage = stage.replace_step(updated_step)
    return run.replace_stage(updated_stage), updated_stage


def record_step_passed(
    run: PipelineRun, stage_definition_id: str, step_definition_id: str
) -> PipelineRun:
    updated_run, updated_stage = _replace_step(
        run,
        stage_definition_id,
        step_definition_id,
        ExecutionStatus.PASSED,
    )
    if all(step.status in SUCCESSFUL_TERMINAL_STATUSES for step in updated_stage.steps):
        updated_stage = transition(updated_stage, ExecutionStatus.PASSED)
        updated_run = updated_run.replace_stage(updated_stage)

    if all(
        stage.status in SUCCESSFUL_TERMINAL_STATUSES for stage in updated_run.stages
    ):
        updated_run = transition(updated_run, ExecutionStatus.PASSED)
    return updated_run


def record_step_skipped(
    run: PipelineRun, stage_definition_id: str, step_definition_id: str
) -> PipelineRun:
    updated_run, updated_stage = _replace_step(
        run,
        stage_definition_id,
        step_definition_id,
        ExecutionStatus.SKIPPED,
    )
    if all(step.status in SUCCESSFUL_TERMINAL_STATUSES for step in updated_stage.steps):
        stage_target = (
            ExecutionStatus.SKIPPED
            if all(
                step.status is ExecutionStatus.SKIPPED
                for step in updated_stage.steps
            )
            else ExecutionStatus.PASSED
        )
        updated_stage = transition(updated_stage, stage_target)
        updated_run = updated_run.replace_stage(updated_stage)
    if all(
        stage.status in SUCCESSFUL_TERMINAL_STATUSES for stage in updated_run.stages
    ):
        updated_run = transition(updated_run, ExecutionStatus.PASSED)
    return updated_run


def _dependent_stage_ids(run: PipelineRun, failed_stage_id: str) -> set[str]:
    blocked = {failed_stage_id}
    changed = True
    while changed:
        changed = False
        for stage in run.resolved_definition.stages:
            if stage.stage_id not in blocked and blocked.intersection(stage.depends_on):
                blocked.add(stage.stage_id)
                changed = True
    blocked.remove(failed_stage_id)
    return blocked


def record_step_failed(
    run: PipelineRun,
    stage_definition_id: str,
    step_definition_id: str,
    *,
    continue_on_error: bool = False,
) -> PipelineRun:
    updated_run, updated_stage = _replace_step(
        run,
        stage_definition_id,
        step_definition_id,
        ExecutionStatus.FAILED,
    )
    if continue_on_error:
        return updated_run

    updated_stage = transition(updated_stage, ExecutionStatus.FAILED)
    updated_run = updated_run.replace_stage(updated_stage)

    for downstream_id in _dependent_stage_ids(updated_run, stage_definition_id):
        downstream = updated_run.stage(downstream_id)
        if downstream.status is ExecutionStatus.PENDING:
            blocked_steps = tuple(
                transition(step, ExecutionStatus.BLOCKED)
                if step.status is ExecutionStatus.PENDING
                else step
                for step in downstream.steps
            )
            downstream = replace(downstream, steps=blocked_steps)
            downstream = transition(downstream, ExecutionStatus.BLOCKED)
            updated_run = updated_run.replace_stage(downstream)
        elif downstream.status not in TERMINAL_STATUSES:
            raise DomainValidationError(
                f"dependent stage {downstream_id} was active when its dependency failed"
            )

    return transition(updated_run, ExecutionStatus.FAILED)


def cancel_run(run: PipelineRun) -> PipelineRun:
    # Idempotently repair snapshots from older workers where only the run was
    # made terminal and child stages/steps were left active.
    cancelled_run = (
        run
        if run.status is ExecutionStatus.CANCELLED
        else transition(run, ExecutionStatus.CANCELLED)
    )
    updated_stages: list[StageRun] = []
    for stage in cancelled_run.stages:
        updated_steps: list[StepRun] = []
        for step in stage.steps:
            if can_transition(step.status, ExecutionStatus.CANCELLED):
                updated_steps.append(transition(step, ExecutionStatus.CANCELLED))
            else:
                updated_steps.append(step)
        stage = replace(stage, steps=tuple(updated_steps))
        if can_transition(stage.status, ExecutionStatus.CANCELLED):
            stage = transition(stage, ExecutionStatus.CANCELLED)
        updated_stages.append(stage)
    return replace(cancelled_run, stages=tuple(updated_stages))
