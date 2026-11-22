import asyncio
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.domain.common.errors import DomainValidationError
from app.domain.pipelines.definitions import ContainerCommand
from app.domain.pipelines.models import PipelineConfigVersion, PipelineDefinitionMode
from app.domain.runs.status import ExecutionStatus
from app.schemas.mappers import _step_run
from app.services.execution.docker import DockerContainerExecutor
from app.services.execution.environment import resolve_environment
from app.services.execution.security import SecretRedactor, classify_log_level
from app.services.pipeline_yaml import PipelineYamlResolver


def test_container_command_carries_validated_environment_references() -> None:
    command = ContainerCommand(
        "python:3.12-slim",
        ("pytest",),
        environment=(("DATABASE_URL", "${workspace_env.DATABASE_URL}"),),
    )

    assert command.environment == (("DATABASE_URL", "${workspace_env.DATABASE_URL}"),)


def test_runtime_environment_uses_declared_workspace_contract(
    tmp_path, monkeypatch
) -> None:
    (tmp_path / ".env.example").write_text(
        "DATABASE_URL=postgresql://example\nUNUSED=value\n", encoding="utf-8"
    )
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:test-value@db:5432/app")

    resolved = resolve_environment(
        (("DATABASE_URL", "${workspace_env.DATABASE_URL}"),), tmp_path
    )

    assert resolved["DATABASE_URL"].endswith("@db:5432/app")
    assert "UNUSED" not in resolved


def test_platform_credentials_cannot_be_requested_by_workloads(
    tmp_path, monkeypatch
) -> None:
    (tmp_path / ".env.example").write_text("POSTGRES_PASSWORD=\n", encoding="utf-8")
    monkeypatch.setenv("POSTGRES_PASSWORD", "platform-only")
    with pytest.raises(DomainValidationError, match="platform credential"):
        resolve_environment(
            (("POSTGRES_PASSWORD", "${workspace_env.POSTGRES_PASSWORD}"),), tmp_path
        )


def test_docker_passes_environment_by_name_without_shell_or_secret_argv(
    tmp_path, monkeypatch
) -> None:
    (tmp_path / ".git").mkdir()
    configured = "postgresql://user:test-value@db:5432/app"
    (tmp_path / ".env.example").write_text("DATABASE_URL=\n", encoding="utf-8")
    monkeypatch.setenv("DATABASE_URL", configured)
    stdout = AsyncMock()
    stdout.read.side_effect = [f"connected {configured}\n".encode(), b""]
    stderr = AsyncMock()
    stderr.read.side_effect = [b"normal progress\n", b""]
    process = AsyncMock()
    process.stdout = stdout
    process.stderr = stderr
    process.returncode = 0
    process.wait = AsyncMock(return_value=0)
    create = AsyncMock(return_value=process)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", create)

    result = asyncio.run(
        DockerContainerExecutor().execute(
            ContainerCommand(
                "python:3.12-slim",
                ("pytest",),
                environment=(("DATABASE_URL", "${workspace_env.DATABASE_URL}"),),
            ),
            tmp_path,
            execution_id="pytest_coverage",
        )
    )

    argv = create.await_args.args
    child_environment = create.await_args.kwargs["env"]
    assert ("--env", "DATABASE_URL") == argv[
        argv.index("--env") : argv.index("--env") + 2
    ]
    assert configured not in argv
    assert "sh" not in argv and "bash" not in argv
    assert argv[argv.index("--cap-drop") + 1] == "ALL"
    assert argv[argv.index("--security-opt") + 1] == "no-new-privileges:true"
    assert argv[argv.index("--network") + 1] == "bridge"
    assert "--cpus" in argv and "--memory" in argv and "--pids-limit" in argv
    assert "--user" in argv and "--tmpfs" in argv
    assert "--privileged" not in argv and "--network=host" not in argv
    assert child_environment["DATABASE_URL"] == configured
    assert child_environment["HOME"] == "/workspace/.sdlc/home"
    assert child_environment["XDG_CACHE_HOME"] == "/workspace/.sdlc/cache"
    assert child_environment["TMPDIR"] == "/workspace/.sdlc/tmp"
    assert (tmp_path / ".sdlc" / "home").is_dir()
    assert (tmp_path / ".sdlc" / "cache").is_dir()
    assert (tmp_path / ".sdlc" / "tmp").is_dir()
    assert "test-value" not in result.stdout
    assert "postgresql://user:***@db:5432/app" in result.stdout
    assert result.stderr == "normal progress\n"


def test_empty_checkout_workspace_stays_empty_before_container_start(
    tmp_path, monkeypatch
) -> None:
    stdout = AsyncMock()
    stdout.read.side_effect = [b"", b""]
    stderr = AsyncMock()
    stderr.read.side_effect = [b"", b""]
    process = AsyncMock()
    process.stdout = stdout
    process.stderr = stderr
    process.returncode = 0
    process.wait = AsyncMock(return_value=0)
    create = AsyncMock(return_value=process)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", create)

    result = asyncio.run(
        DockerContainerExecutor().execute(
            ContainerCommand("alpine/git:2.47.2", ("--version",)), tmp_path
        )
    )

    assert result.succeeded
    assert list(tmp_path.iterdir()) == []
    child_environment = create.await_args.kwargs["env"]
    assert child_environment["HOME"] == "/tmp"
    assert child_environment["XDG_CACHE_HOME"] == "/tmp/cache"
    assert child_environment["TMPDIR"] == "/tmp"


def test_trivy_cache_mount_is_db_only_and_requires_runner_configuration(
    tmp_path, monkeypatch
) -> None:
    stdout = AsyncMock()
    stdout.read.side_effect = [b"", b""]
    stderr = AsyncMock()
    stderr.read.side_effect = [b"", b""]
    process = AsyncMock()
    process.stdout = stdout
    process.stderr = stderr
    process.returncode = 0
    process.wait = AsyncMock(return_value=0)
    create = AsyncMock(return_value=process)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", create)
    command = ContainerCommand(
        "aquasec/trivy:0.58.2",
        ("fs", "/workspace"),
        shared_cache="trivy-db",
    )

    missing = asyncio.run(DockerContainerExecutor().execute(command, tmp_path))
    assert missing.exit_code is None
    assert "cache volume is not configured" in missing.stderr

    result = asyncio.run(
        DockerContainerExecutor(trivy_db_cache_volume="isolated-trivy-db").execute(
            command, tmp_path
        )
    )
    assert result.succeeded
    argv = create.await_args.args
    cache_mount = next(
        value for value in argv if value.startswith("type=volume,src=isolated-trivy-db")
    )
    assert cache_mount.endswith("dst=/root/.cache/trivy/db")


def test_pip_cache_is_persistent_and_scoped_to_pipeline(
    tmp_path, monkeypatch
) -> None:
    stdout = AsyncMock()
    stdout.read.side_effect = [b"", b""]
    stderr = AsyncMock()
    stderr.read.side_effect = [b"", b""]
    process = AsyncMock()
    process.stdout = stdout
    process.stderr = stderr
    process.returncode = 0
    process.wait = AsyncMock(return_value=0)
    create = AsyncMock(return_value=process)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", create)
    workspace = tmp_path / "run-id"
    workspace.mkdir()
    command = ContainerCommand(
        "python:3.13-slim",
        ("python", "-m", "pip", "install", "-r", "requirements.txt"),
    )
    pipeline_id = str(uuid4())

    result = asyncio.run(
        DockerContainerExecutor().execute(
            command, workspace, pip_cache_scope=pipeline_id
        )
    )

    assert result.succeeded
    argv = create.await_args.args
    cache_mount = next(
        value for value in argv if ".pip-cache" in value and "type=bind" in value
    )
    assert pipeline_id in cache_mount
    assert cache_mount.endswith("dst=/workspace/.sdlc/cache/pip")
    child_environment = create.await_args.kwargs["env"]
    assert child_environment["PIP_CACHE_DIR"] == "/workspace/.sdlc/cache/pip"
    assert child_environment["PIP_DISABLE_PIP_VERSION_CHECK"] == "1"
    assert child_environment["PIP_PROGRESS_BAR"] == "off"


def test_python_virtual_environment_uses_per_run_linux_volume(
    tmp_path, monkeypatch
) -> None:
    (tmp_path / ".git").mkdir()
    stdout = AsyncMock()
    stdout.read.side_effect = [b"", b""]
    stderr = AsyncMock()
    stderr.read.side_effect = [b"", b""]
    process = AsyncMock()
    process.stdout = stdout
    process.stderr = stderr
    process.returncode = 0
    process.wait = AsyncMock(return_value=0)
    create = AsyncMock(return_value=process)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", create)
    executor = DockerContainerExecutor()
    executor._prepare_python_venv_volume = AsyncMock(
        return_value=("orvion-pyvenv-run", None)
    )

    result = asyncio.run(
        executor.execute(
            ContainerCommand(
                "python:3.11-slim",
                (
                    "/workspace/.sdlc/venv/bin/python",
                    "-m",
                    "pip",
                    "install",
                    "-r",
                    "requirements.txt",
                ),
            ),
            tmp_path,
        )
    )

    assert result.succeeded
    assert (
        "type=volume,source=orvion-pyvenv-run,target=/workspace/.sdlc/venv"
        in create.await_args.args
    )


def test_pytest_template_does_not_receive_platform_database_credentials() -> None:
    source = (
        Path(__file__).resolve().parents[2]
        / "app"
        / "templates"
        / "python-pipeline.yaml"
    ).read_text(encoding="utf-8")
    pipeline_id = uuid4()
    config = PipelineConfigVersion(
        pipeline_id=pipeline_id,
        version=1,
        definition_mode=PipelineDefinitionMode.STANDARD_TEMPLATE,
        canonical_definition=source,
        content_hash="contract",
    )
    definition = PipelineYamlResolver(
        {
            "runtime_version": "3.12",
            "coverage_threshold": 0,
            "dockerfile_directory": ".",
            "docker_build_context": "/workspace",
            "dockerfile_path": "/workspace/Dockerfile",
        }
    ).resolve(config)
    pytest_command = definition.stage("unit_tests_coverage").steps[0].operation

    assert isinstance(pytest_command, ContainerCommand)
    assert pytest_command.environment == ()


def test_redactor_masks_database_urls_dsns_and_tokens() -> None:
    redacted = SecretRedactor().redact(
        "postgresql://user:value@db:5432/app "
        "host=db dbname=app user=user password=value token=abc123 "
        "Authorization: Bearer bearer-value"
    )

    assert "value" not in redacted
    assert "abc123" not in redacted
    assert "bearer-value" not in redacted
    assert "postgresql://user:***@db:5432/app" in redacted
    assert "password=***" in redacted
    assert "token=***" in redacted


def test_semantic_log_level_detects_errors_without_treating_stderr_as_error() -> None:
    cases = (
        ("[main] INFO profile loaded", "stdout", "INFO"),
        ("[main] INF profile loaded", "stderr", "INFO"),
        ("[manager] WARNING Test in comment", "stderr", "WARNING"),
        ("WRN leaks found: 12", "stderr", "WARNING"),
        ("ERROR something failed", "stderr", "ERROR"),
        ("ERR something failed", "stdout", "ERROR"),
        ("FATAL Fatal error multiple targets", "stderr", "FATAL"),
        ("CRITICAL scanner failure", "stdout", "FATAL"),
        ("DEBUG scanner setup", "stderr", "DEBUG"),
        ("SUCCESS scan completed", "stdout", "SUCCESS"),
        ("8 failed, 23 passed, 7 skipped, 99 warnings", "stdout", "ERROR"),
        ("23 passed, 0 failed", "stdout", "SUCCESS"),
        ("FAILED tests/test_api.py::test_health", "stdout", "ERROR"),
        ("plain stdout output", "stdout", "INFO"),
        ("plain stderr progress", "stderr", "INFO"),
        ("sqlalchemy.exc.OperationalError", "stdout", "ERROR"),
        ("psycopg2.OperationalError", "stdout", "ERROR"),
        ("connection refused", "stdout", "ERROR"),
    )
    for message, stream, expected in cases:
        assert classify_log_level(message, stream) == expected

    assert classify_log_level("collecting tests ...", "stderr") == "INFO"


@pytest.mark.parametrize(
    ("status", "exit_code", "summary", "expected_level"),
    (
        (ExecutionStatus.PASSED, 0, "23 passed, 7 skipped", "SUCCESS"),
        (
            ExecutionStatus.FAILED,
            1,
            "8 failed, 23 passed, 7 skipped, 99 warnings",
            "ERROR",
        ),
    ),
)
def test_pytest_summary_level_preserves_step_outcome(
    run_factory, status, exit_code, summary, expected_level
) -> None:
    run = run_factory()
    stage = run.stages[0]
    definition = replace(
        run.resolved_definition.stages[0].steps[0], continue_on_error=True
    )
    step = replace(
        stage.steps[0],
        status=status,
        exit_code=exit_code,
        stdout=summary + "\n",
        stderr="pytest diagnostic on stderr\n",
    )

    response = _step_run(step, definition)

    assert response.status is status
    assert response.exit_code == exit_code
    assert response.continue_on_error is True
    assert response.log_entries[0].message == summary
    assert response.log_entries[0].level == expected_level
    assert response.log_entries[1].stream == "stderr"
    assert response.log_entries[1].level == "INFO"


def test_step_api_logs_are_redacted_and_semantically_classified(run_factory) -> None:
    run = run_factory()
    stage = run.stages[0]
    definition = run.resolved_definition.stages[0].steps[0]
    step = replace(
        stage.steps[0],
        stdout="sqlalchemy.exc.OperationalError password=test-value\n",
        stderr="collecting tests ...\n",
    )

    response = _step_run(step, definition)

    assert "test-value" not in response.stdout + response.stderr
    assert "collecting tests" in response.stdout
    assert "OperationalError" in response.stderr
    assert [entry.level for entry in response.log_entries] == ["ERROR", "INFO"]


def test_log_level_does_not_control_step_status_and_stream_is_preserved(
    run_factory,
) -> None:
    run = run_factory()
    stage = run.stages[0]
    definition = run.resolved_definition.stages[0].steps[0]

    passed = replace(
        stage.steps[0],
        status=ExecutionStatus.PASSED,
        exit_code=0,
        stderr="[manager] WARNING password=secret-value\n",
    )
    passed_response = _step_run(passed, definition)
    assert passed_response.status is ExecutionStatus.PASSED
    assert passed_response.log_entries[0].stream == "stderr"
    assert passed_response.log_entries[0].level == "WARNING"
    assert "secret-value" not in passed_response.log_entries[0].message

    failed = replace(
        stage.steps[0],
        status=ExecutionStatus.FAILED,
        exit_code=1,
        stderr="[main] INFO scan stopped\n",
    )
    failed_response = _step_run(failed, definition)
    assert failed_response.status is ExecutionStatus.FAILED
    assert failed_response.log_entries[0].stream == "stderr"
    assert failed_response.log_entries[0].level == "INFO"
