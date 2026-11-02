"""Release eligibility derived from the saved pipeline failure policy."""

from app.domain.runs.status import SUCCESSFUL_TERMINAL_STATUSES, ExecutionStatus

_DELIVERY_STAGE_IDS = frozenset(
    {
        "deployment_precheck",
        "migration_precheck",
        "run_migration_job",
        "migration_verification",
        "deploy_application",
        "revision_verification",
        "deployment_status_validation",
        "health_check",
        "approval_gate",
        "promotion_readiness",
    }
)


def is_release_eligible_run(run) -> bool:
    if run.status is ExecutionStatus.PASSED:
        return True
    if run.status is not ExecutionStatus.FAILED:
        return False
    if not run.stages:
        return False
    for stage in run.stages:
        # Release eligibility is determined by CI. Delivery state must not
        # revoke the immutable release while that run is deploying it.
        if stage.stage_definition_id in _DELIVERY_STAGE_IDS:
            continue
        if stage.status is not ExecutionStatus.FAILED:
            if stage.status not in SUCCESSFUL_TERMINAL_STATUSES:
                return False
            continue
        definition = run.resolved_definition.stage(stage.stage_definition_id)
        steps = {item.step_id: item for item in definition.steps}
        if any(
            step.status is ExecutionStatus.FAILED
            and not steps[step.step_definition_id].continue_on_error
            for step in stage.steps
        ):
            return False
    return True
