import asyncio
import sys

import pytest

from app.domain.common.errors import DomainValidationError
from app.domain.pipelines.definitions import ControlledCommand
from app.services.execution.local_process import LocalProcessExecutor


def execute(command: ControlledCommand, workspace):
    return asyncio.run(LocalProcessExecutor().execute(command, workspace))


def test_simple_command_captures_stdout_stderr_exit_code_and_timestamps(
    tmp_path,
) -> None:
    result = execute(
        ControlledCommand(
            (
                sys.executable,
                "-c",
                "import sys; print('real stdout'); "
                "print('real stderr', file=sys.stderr)",
            )
        ),
        tmp_path,
    )

    assert result.succeeded
    assert result.exit_code == 0
    assert result.stdout == "real stdout\r\n" or result.stdout == "real stdout\n"
    assert result.stderr == "real stderr\r\n" or result.stderr == "real stderr\n"
    assert result.started_at <= result.finished_at
    assert result.duration_seconds >= 0


def test_non_zero_exit_code_is_captured(tmp_path) -> None:
    result = execute(
        ControlledCommand((sys.executable, "-c", "raise SystemExit(7)")),
        tmp_path,
    )

    assert not result.succeeded
    assert result.exit_code == 7
    assert not result.timed_out


def test_timeout_kills_process_and_reports_failure(tmp_path) -> None:
    result = execute(
        ControlledCommand(
            (sys.executable, "-c", "import time; time.sleep(5)"),
            timeout_seconds=1,
        ),
        tmp_path,
    )

    assert not result.succeeded
    assert result.timed_out
    assert "timed out after 1 seconds" in result.stderr
    assert result.started_at <= result.finished_at


def test_command_not_found_is_a_captured_start_failure(tmp_path) -> None:
    result = execute(
        ControlledCommand(("definitely-not-a-real-task3-command",)),
        tmp_path,
    )

    assert not result.succeeded
    assert result.exit_code is None
    assert "process start failed" in result.stderr


def test_working_directory_must_stay_inside_workspace(tmp_path) -> None:
    with pytest.raises(DomainValidationError, match="escapes"):
        execute(
            ControlledCommand(
                (sys.executable, "--version"),
                working_directory="../outside",
            ),
            tmp_path,
        )
