import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from app.domain.common.errors import DomainValidationError
from app.domain.pipelines.definitions import ControlledCommand
from app.services.execution.results import CommandExecutionResult
from app.services.execution.stream_capture import BoundedStreamCapture


# Runs ControlledCommand argv directly inside a managed workspace.
# A shell is intentionally never involved in command construction.
class LocalProcessExecutor:
    def __init__(self, capture_max_bytes: int = 262_144) -> None:
        self._capture_max_bytes = capture_max_bytes

    async def execute(
        self,
        command: ControlledCommand,
        workspace: Path,
        on_output: Callable[[str, str], None] | None = None,
        execution_id: str | None = None,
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

        stdout_capture = BoundedStreamCapture(self._capture_max_bytes)
        stderr_capture = BoundedStreamCapture(self._capture_max_bytes)

        async def consume(
            stream: asyncio.StreamReader | None,
            name: str,
            capture: BoundedStreamCapture,
        ) -> None:
            if stream is None:
                return
            while chunk := await stream.read(4096):
                capture.append(chunk)
                if on_output is not None:
                    on_output(name, chunk.decode(errors="replace"))

        readers = (
            asyncio.create_task(consume(process.stdout, "stdout", stdout_capture)),
            asyncio.create_task(consume(process.stderr, "stderr", stderr_capture)),
        )
        timed_out = False
        try:
            if command.timeout_seconds is None:
                await process.wait()
            else:
                await asyncio.wait_for(process.wait(), command.timeout_seconds)
        except TimeoutError:
            timed_out = True
            process.kill()
            await process.wait()
            timeout_message = (
                f"command timed out after {command.timeout_seconds} seconds"
            ).encode()
            emitted = timeout_message
            stderr_capture.append(emitted)
            if on_output is not None:
                on_output("stderr", emitted.decode())
        await asyncio.gather(*readers)
        return CommandExecutionResult(
            stdout=stdout_capture.text(),
            stderr=stderr_capture.text(),
            exit_code=process.returncode,
            started_at=started_at,
            finished_at=datetime.now(UTC),
            timed_out=timed_out,
            stdout_streamed=on_output is not None,
            stderr_streamed=on_output is not None,
            stdout_truncated=stdout_capture.truncated,
            stderr_truncated=stderr_capture.truncated,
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
