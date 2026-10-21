import asyncio
import os
import signal
import subprocess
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
            process_options = (
                {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
                if os.name == "nt"
                else {"start_new_session": True}
            )
            process = await asyncio.create_subprocess_exec(
                *command.argv,
                cwd=working_directory,
                env=_safe_process_environment(),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                **process_options,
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
        except (TimeoutError, asyncio.CancelledError) as exc:
            timed_out = True
            await _terminate_process_tree(process)
            if isinstance(exc, asyncio.CancelledError):
                for reader in readers:
                    reader.cancel()
                await asyncio.gather(*readers, return_exceptions=True)
                raise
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


def _safe_process_environment() -> dict[str, str]:
    """Never pass platform/database/cloud secrets to repository commands."""
    allowed = {
        "PATH",
        "PATHEXT",
        "SYSTEMROOT",
        "WINDIR",
        "COMSPEC",
        "TEMP",
        "TMP",
        "HOME",
        "USERPROFILE",
        "LANG",
        "LC_ALL",
    }
    return {
        name: value for name, value in os.environ.items() if name.upper() in allowed
    }


async def _terminate_process_tree(
    process: asyncio.subprocess.Process, grace_seconds: float = 5.0
) -> None:
    """Cooperatively terminate, then force-kill, the isolated process group."""
    if process.returncode is not None:
        return
    if os.name == "nt":
        process.terminate()
    else:
        os.killpg(process.pid, signal.SIGTERM)
    try:
        await asyncio.wait_for(process.wait(), timeout=grace_seconds)
        return
    except TimeoutError:
        pass
    if os.name == "nt":
        killer = await asyncio.create_subprocess_exec(
            "taskkill",
            "/PID",
            str(process.pid),
            "/T",
            "/F",
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await killer.wait()
    else:
        os.killpg(process.pid, signal.SIGKILL)
    await process.wait()
