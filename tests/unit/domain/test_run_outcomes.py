from collections.abc import Callable
from dataclasses import replace

from app.domain.runs.models import PipelineRun
from app.domain.runs.orchestration import (
    cancel_run,
    record_step_failed,
    record_step_passed,
)
from app.domain.runs.status import ExecutionStatus


def test_successful_steps_complete_stages_and_run(
    run_factory: Callable[..., PipelineRun],
) -> None:
    run = run_factory(
        (
            ("compile-app", (), ("compile",)),
            ("verify-artifact", ("compile-app",), ("verify",)),
        ),
        run_status=ExecutionStatus.RUNNING,
        stage_statuses={
            "compile-app": ExecutionStatus.RUNNING,
            "verify-artifact": ExecutionStatus.RUNNING,
        },
        step_statuses={
            ("compile-app", "compile"): ExecutionStatus.RUNNING,
            ("verify-artifact", "verify"): ExecutionStatus.RUNNING,
        },
    )
    run = record_step_passed(run, "compile-app", "compile")
    assert run.stage("compile-app").status is ExecutionStatus.PASSED
    assert run.status is ExecutionStatus.RUNNING
    run = record_step_passed(run, "verify-artifact", "verify")
    assert run.stage("verify-artifact").status is ExecutionStatus.PASSED
    assert run.status is ExecutionStatus.PASSED
    assert (run.terminal_steps, run.passed_steps, run.failed_steps) == (2, 2, 0)


def test_failure_blocks_all_transitive_downstream_stages(
    run_factory: Callable[..., PipelineRun],
) -> None:
    run = run_factory(
        (
            ("make", (), ("compile",)),
            ("inspect", ("make",), ("scan",)),
            ("release-candidate", ("inspect",), ("assemble",)),
        ),
        run_status=ExecutionStatus.RUNNING,
        stage_statuses={"make": ExecutionStatus.RUNNING},
        step_statuses={("make", "compile"): ExecutionStatus.RUNNING},
    )
    failed = record_step_failed(run, "make", "compile")
    assert failed.status is ExecutionStatus.FAILED
    assert failed.stage("make").status is ExecutionStatus.FAILED
    assert failed.failed_steps == 1
    for stage_id in ("inspect", "release-candidate"):
        stage = failed.stage(stage_id)
        assert stage.status is ExecutionStatus.BLOCKED
        assert all(step.status is ExecutionStatus.BLOCKED for step in stage.steps)


def test_cancellation_preserves_terminal_work_and_cancels_remaining_work(
    run_factory: Callable[..., PipelineRun],
) -> None:
    run = run_factory(
        (
            ("alpha", (), ("done", "active")),
            ("beta", ("alpha",), ("waiting",)),
        ),
        run_status=ExecutionStatus.RUNNING,
        stage_statuses={"alpha": ExecutionStatus.RUNNING},
        step_statuses={
            ("alpha", "done"): ExecutionStatus.PASSED,
            ("alpha", "active"): ExecutionStatus.RUNNING,
        },
    )
    cancelled = cancel_run(run)
    assert cancelled.status is ExecutionStatus.CANCELLED
    assert cancelled.stage("alpha").status is ExecutionStatus.CANCELLED
    assert cancelled.stage("beta").status is ExecutionStatus.CANCELLED
    assert cancelled.stage("alpha").steps[0].status is ExecutionStatus.PASSED
    assert cancelled.stage("alpha").steps[1].status is ExecutionStatus.CANCELLED
    assert cancelled.stage("beta").steps[0].status is ExecutionStatus.CANCELLED


def test_cancellation_repairs_active_children_on_cancelled_snapshot(
    run_factory: Callable[..., PipelineRun],
) -> None:
    run = run_factory(
        (("validate", (), ("dependency-file",)),),
        run_status=ExecutionStatus.RUNNING,
        stage_statuses={"validate": ExecutionStatus.RUNNING},
        step_statuses={
            ("validate", "dependency-file"): ExecutionStatus.RUNNING,
        },
    )

    cancelled = cancel_run(replace(run, status=ExecutionStatus.CANCELLED))

    assert cancelled.status is ExecutionStatus.CANCELLED
    assert cancelled.stage("validate").status is ExecutionStatus.CANCELLED
    assert (
        cancelled.stage("validate").steps[0].status
        is ExecutionStatus.CANCELLED
    )
