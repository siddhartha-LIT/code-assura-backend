import asyncio
from dataclasses import replace

import pytest

from app.core.exceptions import (
    EntityNotFoundError,
    UnsupportedOperationError,
)
from app.crud.memory import InMemoryPipelineRunRepository
from app.domain.common.errors import IllegalStateTransition
from app.domain.pipelines.definitions import (
    BuiltInActionReference,
    GroupDefinition,
    ResolvedPipelineDefinition,
    StageDefinition,
    StepDefinition,
)
from app.domain.runs.status import ExecutionStatus
from app.services.execution import LocalProcessExecutor, LocalRunWorkspace
from app.services.execution.engine import (
    PipelineExecutionEngine,
    PipelineExecutionService,
)
from tests.task3.conftest import RecordingExecutor, command_step, make_run


def run_engine(run, executor, tmp_path):
    engine = PipelineExecutionEngine(executor, LocalRunWorkspace(tmp_path))
    return asyncio.run(engine.execute(run))


def test_success_uses_arbitrary_names_and_captures_runtime_results(
    two_stage_run, tmp_path
) -> None:
    executor = RecordingExecutor()
    result = run_engine(two_stage_run, executor, tmp_path)

    assert executor.calls == ["python-version", "prove-real-execution"]
    assert result.status is ExecutionStatus.PASSED
    assert [stage.status for stage in result.stages] == [
        ExecutionStatus.PASSED,
        ExecutionStatus.PASSED,
    ]
    for stage in result.stages:
        for step in stage.steps:
            assert step.status is ExecutionStatus.PASSED
            assert step.exit_code == 0
            assert step.stdout.startswith("completed")
            assert step.stderr == ""
            assert step.started_at is not None
            assert step.finished_at is not None
            assert step.duration_seconds is not None


def test_execution_checkpoints_expose_running_and_terminal_states(
    two_stage_run, tmp_path
) -> None:
    snapshots = []
    engine = PipelineExecutionEngine(RecordingExecutor(), LocalRunWorkspace(tmp_path))

    result = asyncio.run(engine.execute(two_stage_run, snapshots.append))

    assert snapshots[0].status is ExecutionStatus.RUNNING
    assert any(
        step.status is ExecutionStatus.RUNNING
        for snapshot in snapshots
        for stage in snapshot.stages
        for step in stage.steps
    )
    assert snapshots[-1].status is ExecutionStatus.PASSED
    assert result == snapshots[-1]


def test_step_dependencies_control_order_not_step_names_or_declared_order(
    tmp_path,
) -> None:
    run = make_run(
        (
            StageDefinition(
                stage_id="anything-goes",
                name="Anything Goes",
                order=0,
                steps=(
                    command_step(
                        "second-by-dependency", order=1, depends_on=("first-z",)
                    ),
                    command_step("first-z", order=9),
                    command_step(
                        "third-final",
                        order=0,
                        depends_on=("second-by-dependency",),
                    ),
                ),
            ),
        )
    )
    executor = RecordingExecutor()

    result = run_engine(run, executor, tmp_path)

    assert executor.calls == ["first-z", "second-by-dependency", "third-final"]
    assert result.status is ExecutionStatus.PASSED


def test_three_stage_chain_executes_a_then_b_then_c(tmp_path) -> None:
    stages = (
        StageDefinition("c-random", "C Random", 0, (command_step("c"),), ("b-random",)),
        StageDefinition("b-random", "B Random", 1, (command_step("b"),), ("a-random",)),
        StageDefinition("a-random", "A Random", 9, (command_step("a"),)),
    )
    executor = RecordingExecutor()

    result = run_engine(make_run(stages), executor, tmp_path)

    assert executor.calls == ["a", "b", "c"]
    assert result.status is ExecutionStatus.PASSED


def test_branching_dag_executes_only_dependency_ready_stages(tmp_path) -> None:
    stages = (
        StageDefinition("branch-b", "Branch B", 40, (command_step("b"),), ("root-a",)),
        StageDefinition("tail-d", "Tail D", 0, (command_step("d"),), ("branch-c",)),
        StageDefinition("root-a", "Root A", 30, (command_step("a"),)),
        StageDefinition("branch-c", "Branch C", 10, (command_step("c"),), ("root-a",)),
    )
    executor = RecordingExecutor()

    run_engine(make_run(stages), executor, tmp_path)

    assert executor.calls == ["a", "c", "d", "b"]


def test_nonzero_step_failure_fails_stage_and_run_and_blocks_downstream(
    tmp_path,
) -> None:
    executor = RecordingExecutor(failing_step="python-version")
    stages = (
        StageDefinition(
            "environment-check",
            "Environment Check",
            0,
            (command_step("python-version"),),
        ),
        StageDefinition(
            "quality-whatever",
            "Quality Whatever",
            1,
            (command_step("never-runs"),),
            ("environment-check",),
        ),
    )

    result = run_engine(make_run(stages), executor, tmp_path)

    assert executor.calls == ["python-version"]
    assert result.status is ExecutionStatus.FAILED
    assert result.stage("environment-check").status is ExecutionStatus.FAILED
    failed_step = result.stage("environment-check").steps[0]
    assert failed_step.status is ExecutionStatus.FAILED
    assert failed_step.exit_code == 9
    assert "failed python-version" in failed_step.stderr
    downstream = result.stage("quality-whatever")
    assert downstream.status is ExecutionStatus.BLOCKED
    assert downstream.steps[0].status is ExecutionStatus.BLOCKED


def test_explicit_strict_failure_blocks_pipeline(tmp_path) -> None:
    stages = (
        StageDefinition(
            "strict",
            "Strict",
            0,
            (command_step("strict-failure", continue_on_error=False),),
        ),
        StageDefinition(
            "downstream",
            "Downstream",
            1,
            (command_step("never-runs"),),
            ("strict",),
        ),
    )

    result = run_engine(
        make_run(stages), RecordingExecutor(failing_step="strict-failure"), tmp_path
    )

    assert result.status is ExecutionStatus.FAILED
    assert result.stage("strict").steps[0].status is ExecutionStatus.FAILED
    assert result.stage("downstream").status is ExecutionStatus.BLOCKED


def test_tolerated_failure_remains_failed_and_next_stage_executes(tmp_path) -> None:
    stages = (
        StageDefinition(
            "test",
            "Test",
            0,
            (command_step("allowed-failure", continue_on_error=True),),
        ),
        StageDefinition(
            "security",
            "Security",
            1,
            (command_step("security-scan"),),
            ("test",),
        ),
    )
    executor = RecordingExecutor(failing_step="allowed-failure")

    result = run_engine(make_run(stages), executor, tmp_path)

    failed = result.stage("test").steps[0]
    assert executor.calls == ["allowed-failure", "security-scan"]
    assert failed.status is ExecutionStatus.FAILED
    assert failed.exit_code == 9
    assert failed.stdout == "partial allowed-failure\n"
    assert failed.stderr == "failed allowed-failure\n"
    assert executor.last_result is not None
    assert failed.started_at == executor.last_result.started_at
    assert failed.finished_at == executor.last_result.finished_at
    assert result.stage("test").status is ExecutionStatus.PASSED
    assert result.stage("security").status is ExecutionStatus.PASSED
    assert result.status is ExecutionStatus.PASSED


def _grouped_run(stages, groups):
    run = make_run(stages)
    definition = ResolvedPipelineDefinition(
        id=run.resolved_definition.id,
        config_version_id=run.config_version.id,
        content_hash=run.resolved_definition.content_hash,
        stages=stages,
        groups=groups,
    )
    return replace(run, resolved_definition=definition)


def test_multiple_tolerated_test_failures_allow_security_group(tmp_path) -> None:
    test_stage = StageDefinition(
        "quality",
        "Quality",
        0,
        (
            command_step("ruff", order=0, continue_on_error=True),
            command_step("mypy", order=1, continue_on_error=True),
            command_step("pytest", order=2, continue_on_error=True),
        ),
        group_id="test",
    )
    security_stage = StageDefinition(
        "security-scan",
        "Security Scan",
        1,
        (command_step("semgrep"),),
        group_id="security",
    )
    stages = (test_stage, security_stage)
    groups = (
        GroupDefinition("test", "TEST", 0, (test_stage,)),
        GroupDefinition("security", "SECURITY", 1, (security_stage,), ("test",)),
    )
    executor = RecordingExecutor(failing_steps={"ruff", "mypy", "pytest"})

    result = run_engine(_grouped_run(stages, groups), executor, tmp_path)

    assert executor.calls == ["ruff", "mypy", "pytest", "semgrep"]
    assert all(
        step.status is ExecutionStatus.FAILED
        for step in result.stage("quality").steps
    )
    assert result.stage("security-scan").status is ExecutionStatus.PASSED
    assert result.status is ExecutionStatus.PASSED


def test_strict_security_failure_blocks_package_group(tmp_path) -> None:
    security_stage = StageDefinition(
        "security-scan",
        "Security Scan",
        0,
        (command_step("semgrep", continue_on_error=False),),
        group_id="security",
    )
    package_stage = StageDefinition(
        "package-image",
        "Package Image",
        1,
        (command_step("docker-build"),),
        group_id="package",
    )
    stages = (security_stage, package_stage)
    groups = (
        GroupDefinition("security", "SECURITY", 0, (security_stage,)),
        GroupDefinition("package", "PACKAGE", 1, (package_stage,), ("security",)),
    )
    executor = RecordingExecutor(failing_step="semgrep")

    result = run_engine(_grouped_run(stages, groups), executor, tmp_path)

    assert executor.calls == ["semgrep"]
    assert result.status is ExecutionStatus.FAILED
    assert result.stage("security-scan").status is ExecutionStatus.FAILED
    assert result.stage("package-image").status is ExecutionStatus.BLOCKED
    assert result.stage("package-image").steps[0].status is ExecutionStatus.BLOCKED


def test_command_not_found_propagates_to_runtime_failure(tmp_path) -> None:
    stages = (
        StageDefinition(
            "unknown-tool-stage",
            "Unknown Tool Stage",
            0,
            (
                command_step(
                    "unknown-tool-step",
                    argv=("definitely-not-a-real-task3-command",),
                ),
            ),
        ),
    )

    result = run_engine(make_run(stages), LocalProcessExecutor(), tmp_path)

    step = result.stages[0].steps[0]
    assert result.status is ExecutionStatus.FAILED
    assert step.status is ExecutionStatus.FAILED
    assert step.exit_code is None
    assert "process start failed" in step.stderr


def test_missing_run_and_illegal_reexecution_are_rejected(
    two_stage_run, tmp_path
) -> None:
    store = InMemoryPipelineRunRepository()
    service = PipelineExecutionService(
        store,
        PipelineExecutionEngine(RecordingExecutor(), LocalRunWorkspace(tmp_path)),
    )
    with pytest.raises(EntityNotFoundError):
        asyncio.run(service.execute(two_stage_run.id))

    store.add(two_stage_run)
    first = asyncio.run(service.execute(two_stage_run.id))
    assert store.get(two_stage_run.id) == first
    with pytest.raises(IllegalStateTransition):
        asyncio.run(service.execute(two_stage_run.id))


def test_built_in_actions_are_explicitly_unsupported(two_stage_run, tmp_path) -> None:
    definition = two_stage_run.resolved_definition.stages[0]
    unsupported = StepDefinition(
        "future-action",
        "Future Action",
        0,
        BuiltInActionReference("future.action", "1"),
    )
    run = make_run(
        (
            StageDefinition(
                definition.stage_id,
                definition.name,
                definition.order,
                (unsupported,),
            ),
        )
    )

    with pytest.raises(UnsupportedOperationError, match="ControlledCommand only"):
        run_engine(run, RecordingExecutor(), tmp_path)
