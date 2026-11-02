import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from app.core.exceptions import (
    ConflictError,
    EntityNotFoundError,
    UnsupportedOperationError,
)
from app.crud.memory import InMemoryPipelineRunRepository
from app.domain.pipelines.definitions import (
    BuiltInActionReference,
    ContainerCommand,
    GroupDefinition,
    ResolvedPipelineDefinition,
    StageDefinition,
    StepDefinition,
)
from app.domain.runs.orchestration import record_step_skipped
from app.domain.runs.status import ExecutionStatus
from app.schemas.mappers import _step_run
from app.services.execution import LocalProcessExecutor, LocalRunWorkspace
from app.services.execution.engine import (
    CommandExecutionResult,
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


def test_executor_skip_marks_step_and_stage_skipped_without_failing_run(
    tmp_path,
) -> None:
    class SkippingExecutor:
        async def execute(self, command, workspace, on_output=None):
            now = datetime.now(UTC)
            return CommandExecutionResult(
                "Azure deployment is not configured for this pipeline.\n",
                "",
                0,
                now,
                now,
                skipped=True,
            )

    run = make_run(
        (StageDefinition("deploy", "Deploy", 0, (command_step("deploy"),)),)
    )

    result = run_engine(run, SkippingExecutor(), tmp_path)

    assert result.stage("deploy").steps[0].status is ExecutionStatus.SKIPPED
    assert result.stage("deploy").status is ExecutionStatus.SKIPPED
    assert result.status is ExecutionStatus.PASSED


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
    assert any(
        step.status is ExecutionStatus.RUNNING and step.stdout.startswith("completed")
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


@pytest.mark.parametrize(
    ("message", "exit_code", "expected_status", "expected_level"),
    [
        (
            "[manager] WARNING informational warning\n",
            0,
            ExecutionStatus.PASSED,
            "WARNING",
        ),
        ("[main] INFO command failed\n", 1, ExecutionStatus.FAILED, "INFO"),
    ],
)
def test_exit_code_controls_status_independently_from_stderr_level(
    tmp_path, message, exit_code, expected_status, expected_level
) -> None:
    class StderrExecutor:
        async def execute(self, command, workspace, on_output=None):
            del command, workspace
            now = datetime.now(UTC)
            if on_output is not None:
                on_output("stderr", message)
            return CommandExecutionResult("", message, exit_code, now, now)

    definition = command_step("semantic-status")
    run = make_run((StageDefinition("semantic", "Semantic", 0, (definition,)),))

    result = run_engine(run, StderrExecutor(), tmp_path)
    step = result.stages[0].steps[0]
    response = _step_run(step, definition)

    assert step.status is expected_status
    assert response.log_entries[0].stream == "stderr"
    assert response.log_entries[0].level == expected_level


@pytest.mark.parametrize(
    ("severity", "expected_status"),
    [("WARNING", ExecutionStatus.PASSED), ("ERROR", ExecutionStatus.FAILED)],
)
def test_engine_applies_semgrep_report_policy(
    tmp_path, severity, expected_status
) -> None:
    class SemgrepExecutor:
        async def execute(
            self, command, workspace, on_output=None, execution_id=None
        ):
            del command, on_output, execution_id
            report = workspace / ".sdlc" / "semgrep.json"
            report.parent.mkdir(parents=True, exist_ok=True)
            report.write_text(
                json.dumps(
                    {
                        "results": [
                            {"check_id": "rule", "extra": {"severity": severity}}
                        ]
                    }
                ),
                encoding="utf-8",
            )
            now = datetime.now(UTC)
            return CommandExecutionResult("", "", 0, now, now)

    step = StepDefinition(
        step_id="semgrep",
        name="Semgrep",
        order=0,
        operation=ContainerCommand(
            image="semgrep/semgrep:1.90.0",
            argv=("semgrep", "scan"),
        ),
    )

    result = run_engine(
        make_run((StageDefinition("security", "Security", 0, (step,)),)),
        SemgrepExecutor(),
        tmp_path,
    )

    assert result.stage("security").steps[0].status is expected_status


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
    assert failed.started_at is not None
    assert failed.finished_at is not None
    assert result.stage("test").status is ExecutionStatus.FAILED
    assert result.stage("security").status is ExecutionStatus.PASSED
    assert result.status is ExecutionStatus.FAILED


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


def _delivery_run(*, strict_dev_step: str | None = None):
    package_steps = (
        ("build_application_image", False),
        ("trivy_built_image", True),
        ("record_image_metadata", False),
        ("publish_image", True),
        ("record_image_digest", True),
    )
    dev_step_ids = (
        "precheck_dev_deployment",
        "deploy_immutable_image",
        "verify_revision",
        "validate_deployment_status",
        "application_health_check",
    )
    stages = tuple(
        StageDefinition(
            step_id,
            step_id,
            order,
            (command_step(step_id, continue_on_error=continue_on_error),),
            group_id="package",
        )
        for order, (step_id, continue_on_error) in enumerate(package_steps)
    ) + tuple(
        StageDefinition(
            step_id,
            step_id,
            order,
            (
                command_step(
                    step_id,
                    continue_on_error=step_id != strict_dev_step,
                ),
            ),
            group_id="dev",
        )
        for order, step_id in enumerate(dev_step_ids, start=len(package_steps))
    )
    package_stages = stages[: len(package_steps)]
    dev_stages = stages[len(package_steps) :]
    groups = (
        GroupDefinition("package", "PACKAGE", 0, package_stages),
        GroupDefinition("dev", "DEV", 1, dev_stages, ("package",)),
    )
    return _grouped_run(stages, groups), tuple(
        step_id for step_id, _ in package_steps
    ) + dev_step_ids


def test_strict_image_build_failure_blocks_package_and_dev(tmp_path) -> None:
    run, step_ids = _delivery_run()
    executor = RecordingExecutor(failing_step="build_application_image")

    result = run_engine(run, executor, tmp_path)

    assert executor.calls == ["build_application_image"]
    assert result.status is ExecutionStatus.FAILED
    assert result.stage("build_application_image").steps[0].status is (
        ExecutionStatus.FAILED
    )
    assert all(
        result.stage(step_id).steps[0].status is ExecutionStatus.BLOCKED
        for step_id in step_ids[1:]
    )


def test_grouped_retry_skips_upstream_then_runs_each_following_stage(tmp_path) -> None:
    run, step_ids = _delivery_run()
    run = record_step_skipped(run, step_ids[0], step_ids[0])
    executor = RecordingExecutor()

    result = run_engine(run, executor, tmp_path)

    assert result.status is ExecutionStatus.PASSED
    assert executor.calls == list(step_ids[1:])


def test_tolerated_package_and_dev_failures_remain_failed_and_all_execute(
    tmp_path,
) -> None:
    run, step_ids = _delivery_run()
    tolerated_failures = {
        "publish_image",
        "record_image_digest",
        "precheck_dev_deployment",
        "deploy_immutable_image",
        "verify_revision",
        "validate_deployment_status",
        "application_health_check",
    }
    executor = RecordingExecutor(failing_steps=tolerated_failures)

    result = run_engine(run, executor, tmp_path)

    assert executor.calls == list(step_ids)
    assert result.status is ExecutionStatus.FAILED
    assert all(
        result.stage(step_id).steps[0].status is ExecutionStatus.FAILED
        for step_id in tolerated_failures
    )
    assert all(
        result.stage(step_id).steps[0].exit_code == 9 for step_id in tolerated_failures
    )
    assert result.stage("build_application_image").status is ExecutionStatus.PASSED
    assert result.stage("application_health_check").status is ExecutionStatus.FAILED


@pytest.mark.parametrize(
    "strict_step",
    [
        "precheck_dev_deployment",
        "deploy_immutable_image",
        "verify_revision",
        "validate_deployment_status",
        "application_health_check",
    ],
)
def test_each_dev_step_can_be_made_independently_strict(
    tmp_path, strict_step: str
) -> None:
    run, step_ids = _delivery_run(strict_dev_step=strict_step)
    executor = RecordingExecutor(failing_step=strict_step)

    result = run_engine(run, executor, tmp_path)

    strict_index = step_ids.index(strict_step)
    assert executor.calls == list(step_ids[: strict_index + 1])
    assert result.status is ExecutionStatus.FAILED
    assert result.stage(strict_step).steps[0].status is ExecutionStatus.FAILED
    assert all(
        result.stage(step_id).steps[0].status is ExecutionStatus.BLOCKED
        for step_id in step_ids[strict_index + 1 :]
    )


def test_missing_runtime_output_is_a_tolerated_failed_step(tmp_path) -> None:
    digest_stage = StageDefinition(
        "capture_digest",
        "Capture Digest",
        0,
        (
            StepDefinition(
                "record_image_digest",
                "Record Image Digest",
                0,
                ContainerCommand(
                    image="busybox:1.37",
                    argv=("printf", "%s", "${outputs.image_digest}"),
                ),
                continue_on_error=True,
            ),
        ),
        group_id="package",
    )
    dev_stage = StageDefinition(
        "deployment_precheck",
        "Deployment Precheck",
        1,
        (command_step("precheck_dev_deployment"),),
        group_id="dev",
    )
    run = _grouped_run(
        (digest_stage, dev_stage),
        (
            GroupDefinition("package", "PACKAGE", 0, (digest_stage,)),
            GroupDefinition("dev", "DEV", 1, (dev_stage,), ("package",)),
        ),
    )
    executor = RecordingExecutor()

    result = run_engine(run, executor, tmp_path)

    digest = result.stage("capture_digest").steps[0]
    assert executor.calls == ["precheck_dev_deployment"]
    assert digest.status is ExecutionStatus.FAILED
    assert digest.exit_code is None
    assert digest.stdout == ""
    assert "runtime value is not available: outputs.image_digest" in digest.stderr
    assert result.stage("deployment_precheck").status is ExecutionStatus.PASSED
    assert result.stage("capture_digest").status is ExecutionStatus.FAILED
    assert result.status is ExecutionStatus.FAILED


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
        step.status is ExecutionStatus.FAILED for step in result.stage("quality").steps
    )
    assert result.stage("security-scan").status is ExecutionStatus.PASSED
    assert result.stage("quality").status is ExecutionStatus.FAILED
    assert result.status is ExecutionStatus.FAILED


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
    with pytest.raises(ConflictError):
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
