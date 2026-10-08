import asyncio
import uuid
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from app.domain.pipelines.definitions import ContainerCommand, ControlledCommand
from app.services.execution.local_process import LocalProcessExecutor
from app.services.execution.results import CommandExecutionResult


class DockerContainerExecutor:
    def __init__(self, workspace_volume: str | None = None) -> None:
        self._workspace_volume = workspace_volume

    async def execute(
        self, command: ContainerCommand, workspace: Path
    ) -> CommandExecutionResult:
        started_at = datetime.now(UTC)
        container_name = f"sdlc-{workspace.name[:12]}-{uuid.uuid4().hex[:8]}"
        mount, mount_error = await self._mount(workspace)
        if mount_error:
            return CommandExecutionResult(
                stdout="",
                stderr=mount_error,
                exit_code=None,
                started_at=started_at,
                finished_at=datetime.now(UTC),
            )
        workdir = PurePosixPath("/workspace")
        if command.working_directory:
            workdir /= command.working_directory.replace("\\", "/")
        socket_mount = (
            ("--mount", "type=bind,src=/var/run/docker.sock,dst=/var/run/docker.sock")
            if command.mount_docker_socket
            else ()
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
            *socket_mount,
            command.image,
            *command.argv,
        )
        try:
            process = await asyncio.create_subprocess_exec(
                *argv,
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
            await self._remove(container_name)
            stdout, stderr = await communication
            message = (
                f"container timed out after {command.timeout_seconds} seconds"
            ).encode()
            stderr += (b"\n" if stderr else b"") + message
        return CommandExecutionResult(
            stdout=stdout.decode(errors="replace"),
            stderr=stderr.decode(errors="replace"),
            exit_code=process.returncode,
            started_at=started_at,
            finished_at=datetime.now(UTC),
            timed_out=timed_out,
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

    def __init__(self, workspace_volume: str | None = None) -> None:
        self._local = LocalProcessExecutor()
        self._docker = DockerContainerExecutor(workspace_volume)

    async def execute(
        self, command: ControlledCommand | ContainerCommand, workspace: Path
    ) -> CommandExecutionResult:
        if isinstance(command, ContainerCommand):
            return await self._docker.execute(command, workspace)
        return await self._local.execute(command, workspace)
