import asyncio
import re
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from app.domain.common.errors import DomainValidationError
from app.domain.pipelines.definitions import ContainerCommand, ControlledCommand
from app.services.execution.environment import resolve_environment
from app.services.execution.local_process import (
    LocalProcessExecutor,
    _safe_process_environment,
)
from app.services.execution.results import CommandExecutionResult
from app.services.execution.security import SecretRedactor
from app.services.execution.stream_capture import BoundedStreamCapture


class DockerContainerExecutor:
    def __init__(
        self,
        workspace_volume: str | None = None,
        capture_max_bytes: int = 262_144,
        trivy_db_cache_volume: str | None = None,
    ) -> None:
        self._workspace_volume = workspace_volume
        self._capture_max_bytes = capture_max_bytes
        self._trivy_db_cache_volume = trivy_db_cache_volume

    async def execute(
        self,
        command: ContainerCommand,
        workspace: Path,
        on_output: Callable[[str, str], None] | None = None,
        execution_id: str | None = None,
    ) -> CommandExecutionResult:
        started_at = datetime.now(UTC)
        if command.mount_docker_socket:
            return CommandExecutionResult(
                stdout="",
                stderr=(
                    "execution blocked: Docker socket access is not an authorized "
                    "runner capability\n"
                ),
                exit_code=None,
                started_at=started_at,
                finished_at=datetime.now(UTC),
            )
        step_identity = re.sub(r"[^a-zA-Z0-9_.-]+", "-", execution_id or "step")
        container_name = (
            f"sdlc-{workspace.name[:16]}-{step_identity[:20]}-{uuid.uuid4().hex[:8]}"
        )[:63]
        mount, mount_error = await self._mount(workspace)
        if mount_error:
            return CommandExecutionResult(
                stdout="",
                stderr=mount_error,
                exit_code=None,
                started_at=started_at,
                finished_at=datetime.now(UTC),
            )
        try:
            environment = resolve_environment(command.environment, workspace)
        except DomainValidationError as exc:
            return CommandExecutionResult(
                stdout="",
                stderr=f"runtime environment configuration failed: {exc}\n",
                exit_code=None,
                started_at=started_at,
                finished_at=datetime.now(UTC),
            )
        secret_values = tuple(
            value
            for name, value in environment.items()
            if re.search(r"(?:PASSWORD|TOKEN|PAT|API_KEY|SECRET|ACCOUNT_KEY)$", name)
        )
        redactor = SecretRedactor(*secret_values)
        workdir = PurePosixPath("/workspace")
        if command.working_directory:
            workdir /= command.working_directory.replace("\\", "/")
        socket_mount = (
            ("--mount", "type=bind,src=/var/run/docker.sock,dst=/var/run/docker.sock")
            if command.mount_docker_socket
            else ()
        )
        cache_mount = ()
        if command.shared_cache == "trivy-db":
            if not self._trivy_db_cache_volume:
                return CommandExecutionResult(
                    stdout="",
                    stderr="Trivy DB cache volume is not configured\n",
                    exit_code=None,
                    started_at=started_at,
                    finished_at=datetime.now(UTC),
                )
            cache_mount = (
                "--mount",
                "type=volume,src="
                + self._trivy_db_cache_volume
                + ",dst=/root/.cache/trivy/db",
            )
        argv = (
            "docker",
            "run",
            "--rm",
            "--name",
            container_name,
            "--mount",
            mount,
            "--workdir",
            str(workdir),
            *(item for name in environment for item in ("--env", name)),
            *socket_mount,
            *cache_mount,
            command.image,
            *command.argv,
        )
        try:
            process = await asyncio.create_subprocess_exec(
                *argv,
                env={**_safe_process_environment(), **environment},
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError as exc:
            return CommandExecutionResult(
                stdout="",
                stderr=f"container start failed: {exc}",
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
            pending = ""
            while chunk := await stream.read(4096):
                capture.append(chunk)
                pending += chunk.decode(errors="replace")
                lines = pending.splitlines(keepends=True)
                pending = ""
                for index, line in enumerate(lines):
                    complete = line.endswith(("\n", "\r"))
                    if index == len(lines) - 1 and not complete:
                        pending = line
                    elif on_output is not None:
                        on_output(name, redactor.redact(line))
            if pending and on_output is not None:
                on_output(name, redactor.redact(pending))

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
            await self._remove(container_name)
            await process.wait()
            if isinstance(exc, asyncio.CancelledError):
                for reader in readers:
                    reader.cancel()
                await asyncio.gather(*readers, return_exceptions=True)
                raise
            message = (
                f"container timed out after {command.timeout_seconds} seconds"
            ).encode()
            emitted = message
            stderr_capture.append(emitted)
            if on_output is not None:
                on_output("stderr", emitted.decode())
        await asyncio.gather(*readers)
        return CommandExecutionResult(
            stdout=redactor.redact(stdout_capture.text()),
            stderr=redactor.redact(stderr_capture.text()),
            exit_code=process.returncode,
            started_at=started_at,
            finished_at=datetime.now(UTC),
            timed_out=timed_out,
            stdout_streamed=on_output is not None,
            stderr_streamed=on_output is not None,
            stdout_truncated=stdout_capture.truncated,
            stderr_truncated=stderr_capture.truncated,
        )

    async def _mount(self, workspace: Path) -> tuple[str, str | None]:
        if self._workspace_volume:
            try:
                inspect = await asyncio.create_subprocess_exec(
                    "docker",
                    "volume",
                    "inspect",
                    "--format",
                    "{{.Mountpoint}}",
                    self._workspace_volume,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                stdout, stderr = await inspect.communicate()
            except OSError as exc:
                return "", f"Docker volume inspection failed: {exc}"
            if inspect.returncode != 0:
                return "", stderr.decode(errors="replace")
            mountpoint = stdout.decode(errors="replace").strip()
            if not mountpoint.startswith("/") or "\n" in mountpoint:
                return "", "Docker returned an invalid workspace volume mountpoint"
            source = PurePosixPath(mountpoint) / workspace.name
            return (
                f"type=bind,src={source},dst=/workspace",
                None,
            )
        return f"type=bind,src={workspace.resolve()},dst=/workspace", None

    @staticmethod
    async def _remove(container_name: str) -> None:
        try:
            cleanup = await asyncio.create_subprocess_exec(
                "docker",
                "rm",
                "--force",
                container_name,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await cleanup.wait()
        except OSError:
            pass


class LocalCommandExecutor:
    """Dispatches legacy local commands and pipeline image commands safely."""

    def __init__(
        self,
        workspace_volume: str | None = None,
        capture_max_bytes: int = 262_144,
        trivy_db_cache_volume: str | None = None,
    ) -> None:
        self._local = LocalProcessExecutor(capture_max_bytes)
        self._docker = DockerContainerExecutor(
            workspace_volume, capture_max_bytes, trivy_db_cache_volume
        )

    async def execute(
        self,
        command: ControlledCommand | ContainerCommand,
        workspace: Path,
        on_output: Callable[[str, str], None] | None = None,
        execution_id: str | None = None,
    ) -> CommandExecutionResult:
        if isinstance(command, ContainerCommand):
            return await self._docker.execute(
                command, workspace, on_output, execution_id
            )
        return await self._local.execute(command, workspace, on_output)
