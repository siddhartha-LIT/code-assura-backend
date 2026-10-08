import asyncio
from datetime import UTC, datetime
from pathlib import Path

from app.domain.common.errors import DomainValidationError
from app.domain.pipelines.definitions import ControlledCommand
from app.services.execution.results import CommandExecutionResult


# Runs ControlledCommand argv directly inside a managed workspace.
# A shell is intentionally never involved in command construction.
class LocalProcessExecutor:
    async def execute(
        self, command: ControlledCommand, workspace: Path
    ) -> CommandExecutionResult:
        started_at = datetime.now(UTC)
        try:
            working_directory = self._working_directory(command, workspace)
            process = await asyncio.create_subprocess_exec(
                *command.argv,
                cwd=working_directory,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except DomainValidationError:
            raise
        except OSError as exc:
            return CommandExecutionResult(
                stdout="",
                stderr=f"process start failed: {exc}",
                exit_code=None,
                started_at=started_at,
                finished_at=datetime.now(UTC),
            )

        communication = asyncio.create_task(process.communicate())
        timed_out = False
        try:
            if command.timeout_seconds is None:
                stdout, stderr = await communication
            else:
                stdout, stderr = await asyncio.wait_for(
                    asyncio.shield(communication), command.timeout_seconds
                )
        except TimeoutError:
            timed_out = True
            process.kill()
            stdout, stderr = await communication
            timeout_message = (
                f"command timed out after {command.timeout_seconds} seconds"
            ).encode()
            stderr = stderr + (b"\n" if stderr else b"") + timeout_message

        return CommandExecutionResult(
            stdout=stdout.decode(errors="replace"),
            stderr=stderr.decode(errors="replace"),
            exit_code=process.returncode,
            started_at=started_at,
            finished_at=datetime.now(UTC),
            timed_out=timed_out,
        )

    @staticmethod
    def _working_directory(command: ControlledCommand, workspace: Path) -> Path:
        root = workspace.resolve()
        requested = Path(command.working_directory or ".")
        if requested.is_absolute():
            raise DomainValidationError(
                "controlled command working_directory must be workspace-relative"
            )
        candidate = (root / requested).resolve()
        if candidate != root and root not in candidate.parents:
            raise DomainValidationError(
                "controlled command working_directory escapes the run workspace"
            )
        return candidate
