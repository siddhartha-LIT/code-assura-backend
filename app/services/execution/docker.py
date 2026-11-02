import asyncio
import hashlib
import os
import re
import shutil
import sys
import uuid
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from app.domain.common.errors import DomainValidationError
from app.domain.pipelines.definitions import (
    BuiltInActionReference,
    ContainerCommand,
    ControlledCommand,
)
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
        *,
        cpu_limit: float = 1.0,
        memory_limit: str = "1g",
        pids_limit: int = 256,
        user: str = "65532:65532",
        default_timeout_seconds: int = 900,
    ) -> None:
        self._workspace_volume = workspace_volume
        self._capture_max_bytes = capture_max_bytes
        self._trivy_db_cache_volume = trivy_db_cache_volume
        self._cpu_limit = cpu_limit
        self._memory_limit = memory_limit
        self._pids_limit = pids_limit
        self._user = user
        self._default_timeout_seconds = default_timeout_seconds
        self._prepared_python_venv_volumes: set[str] = set()
        self._python_venv_volume_lock = asyncio.Lock()

    async def execute(
        self,
        command: ContainerCommand,
        workspace: Path,
        on_output: Callable[[str, str], None] | None = None,
        execution_id: str | None = None,
        pip_cache_scope: str | None = None,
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
        pip_cache_mount: tuple[str, ...] = ()
        if pip_cache_scope is not None:
            if self._workspace_volume:
                return CommandExecutionResult(
                    stdout="",
                    stderr=(
                        "pipeline pip cache requires a bind-mounted runner "
                        "workspace\n"
                    ),
                    exit_code=None,
                    started_at=started_at,
                    finished_at=datetime.now(UTC),
                )
            if not re.fullmatch(r"[0-9a-fA-F-]{36}", pip_cache_scope):
                return CommandExecutionResult(
                    stdout="",
                    stderr="pipeline pip cache scope is invalid\n",
                    exit_code=None,
                    started_at=started_at,
                    finished_at=datetime.now(UTC),
                )
            image_key = hashlib.sha256(command.image.encode("utf-8")).hexdigest()[:16]
            cache_root = workspace.parent.resolve() / ".pip-cache"
            cache_directory = (cache_root / pip_cache_scope / image_key).resolve()
            if cache_directory.parents[1] != cache_root:
                return CommandExecutionResult(
                    stdout="",
                    stderr="pipeline pip cache path escaped its runner root\n",
                    exit_code=None,
                    started_at=started_at,
                    finished_at=datetime.now(UTC),
                )
            cache_directory.mkdir(parents=True, exist_ok=True)
            # Workload containers run as the configured non-root UID, which may
            # differ from the native worker account that prepared the cache.
            os.chmod(cache_directory, 0o777)
            environment.setdefault("PIP_CACHE_DIR", "/workspace/.sdlc/cache/pip")
            environment.setdefault("PIP_DISABLE_PIP_VERSION_CHECK", "1")
            environment.setdefault("PIP_PROGRESS_BAR", "off")
            pip_cache_mount = (
                "--mount",
                "type=bind,src="
                + str(cache_directory)
                + ",dst=/workspace/.sdlc/cache/pip",
            )
        # Source checkout must receive a completely empty destination. Once a
        # repository exists, keep scanner state in the mounted workspace so
        # non-root containers have writable HOME/cache/temp directories.
        workspace_has_content = any(workspace.iterdir())
        if workspace_has_content:
            runtime_root = workspace / ".sdlc"
            for directory in ("home", "cache", "tmp"):
                (runtime_root / directory).mkdir(parents=True, exist_ok=True)
            environment.setdefault("HOME", "/workspace/.sdlc/home")
            environment.setdefault("XDG_CACHE_HOME", "/workspace/.sdlc/cache")
            environment.setdefault("TMPDIR", "/workspace/.sdlc/tmp")
        else:
            environment.setdefault("HOME", "/tmp")
            environment.setdefault("XDG_CACHE_HOME", "/tmp/cache")
            environment.setdefault("TMPDIR", "/tmp")
        python_venv_mount: tuple[str, ...] = ()
        uses_shared_python_venv = any(
            argument == "/workspace/.sdlc/venv"
            or argument.startswith("/workspace/.sdlc/venv/")
            for argument in command.argv
        )
        if (
            workspace_has_content
            and command.image.startswith("python:")
            and uses_shared_python_venv
        ):
            venv_volume, venv_error = await self._prepare_python_venv_volume(
                workspace, command.image
            )
            if venv_error:
                return CommandExecutionResult(
                    stdout="",
                    stderr=venv_error,
                    exit_code=None,
                    started_at=started_at,
                    finished_at=datetime.now(UTC),
                )
            python_venv_mount = (
                "--mount",
                f"type=volume,source={venv_volume},target=/workspace/.sdlc/venv",
            )
        secret_values = tuple(
            value
            for name, value in environment.items()
            if re.search(
                r"(?:PASSWORD|TOKEN|PAT|API_KEY|SECRET|ACCOUNT_KEY)$"
                r"|^GIT_CONFIG_VALUE_[0-9]+$",
                name,
            )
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
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges:true",
            "--network",
            "bridge",
            "--cpus",
            str(self._cpu_limit),
            "--memory",
            self._memory_limit,
            "--pids-limit",
            str(self._pids_limit),
            "--user",
            self._user,
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,nodev,size=256m",
            "--mount",
            mount,
            "--workdir",
            str(workdir),
            *(item for name in environment for item in ("--env", name)),
            *socket_mount,
            *cache_mount,
            *pip_cache_mount,
            *python_venv_mount,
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
            timeout_seconds = min(
                command.timeout_seconds or self._default_timeout_seconds,
                self._default_timeout_seconds,
            )
            await asyncio.wait_for(process.wait(), timeout_seconds)
        except (TimeoutError, asyncio.CancelledError) as exc:
            timed_out = True
            await self._remove(container_name)
            await process.wait()
            if isinstance(exc, asyncio.CancelledError):
                for reader in readers:
                    reader.cancel()
                await asyncio.gather(*readers, return_exceptions=True)
                raise
            message = (f"container timed out after {timeout_seconds} seconds").encode()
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

    def _python_venv_volume_name(self, workspace: Path | str) -> str:
        workspace_name = Path(workspace).name
        safe_name = re.sub(r"[^a-z0-9_.-]+", "-", workspace_name.casefold()).strip(
            ".-"
        )
        suffix = hashlib.sha256(workspace_name.encode("utf-8")).hexdigest()[:12]
        return f"orvion-pyvenv-{safe_name[:40] or 'run'}-{suffix}"

    async def _prepare_python_venv_volume(
        self, workspace: Path, image: str
    ) -> tuple[str, str | None]:
        volume_name = self._python_venv_volume_name(workspace)
        async with self._python_venv_volume_lock:
            if volume_name in self._prepared_python_venv_volumes:
                return volume_name, None
            try:
                create = await asyncio.create_subprocess_exec(
                    "docker",
                    "volume",
                    "create",
                    "--label",
                    "orvion.resource=python-venv",
                    "--label",
                    f"orvion.run-id={workspace.name}",
                    volume_name,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.PIPE,
                )
                _, create_error = await create.communicate()
                if create.returncode != 0:
                    return volume_name, create_error.decode(errors="replace")
                prepare = await asyncio.create_subprocess_exec(
                    "docker",
                    "run",
                    "--rm",
                    "--network",
                    "none",
                    "--cap-drop",
                    "ALL",
                    "--cap-add",
                    "CHOWN",
                    "--security-opt",
                    "no-new-privileges:true",
                    "--user",
                    "0:0",
                    "--read-only",
                    "--mount",
                    f"type=volume,source={volume_name},target=/venv",
                    image,
                    "chown",
                    self._user,
                    "/venv",
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.PIPE,
                )
                _, prepare_error = await prepare.communicate()
            except OSError as exc:
                return volume_name, f"Python environment volume setup failed: {exc}"
            if prepare.returncode != 0:
                return volume_name, prepare_error.decode(errors="replace")
            self._prepared_python_venv_volumes.add(volume_name)
            return volume_name, None

    async def cleanup_python_venv(self, workspace: Path | str) -> None:
        volume_name = self._python_venv_volume_name(workspace)
        try:
            cleanup = await asyncio.create_subprocess_exec(
                "docker",
                "volume",
                "rm",
                "--force",
                volume_name,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await cleanup.wait()
        except OSError:
            return
        self._prepared_python_venv_volumes.discard(volume_name)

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


class DockerOnlyCommandExecutor:
    """LOCAL_DOCKER execution boundary; host commands are never dispatched."""

    def __init__(
        self,
        workspace_volume=None,
        capture_max_bytes=262_144,
        trivy_db_cache_volume=None,
        *,
        cpu_limit=1.0,
        memory_limit="1g",
        pids_limit=256,
        user="65532:65532",
        default_timeout_seconds=900,
        acr_subscription_id=None,
        acr_login_server=None,
    ) -> None:
        self._docker = DockerContainerExecutor(
            workspace_volume,
            capture_max_bytes,
            trivy_db_cache_volume,
            cpu_limit=cpu_limit,
            memory_limit=memory_limit,
            pids_limit=pids_limit,
            user=user,
            default_timeout_seconds=default_timeout_seconds,
        )
        self._acr_subscription_id = (acr_subscription_id or "").strip()
        self._acr_login_server = (acr_login_server or "").strip().rstrip("/").casefold()
        self._default_timeout_seconds = default_timeout_seconds

    async def execute(
        self, command, workspace, on_output=None, execution_id=None
    ) -> CommandExecutionResult:
        if not isinstance(command, ContainerCommand):
            now = datetime.now(UTC)
            return CommandExecutionResult(
                "",
                "execution blocked: host commands are forbidden by LOCAL_DOCKER\n",
                126,
                now,
                now,
            )
        return await self._docker.execute(command, workspace, on_output, execution_id)

    async def execute_for_run(
        self, command, run, workspace, on_output=None, execution_id=None
    ) -> CommandExecutionResult:
        if not isinstance(command, ContainerCommand) or not command.mount_docker_socket:
            pip_cache_scope = None
            executable = (
                command.argv[0].replace("\\", "/").rsplit("/", 1)[-1].lower()
                if isinstance(command, ContainerCommand) and command.argv
                else ""
            )
            if (
                executable.startswith("python")
                and len(command.argv) >= 4
                and command.argv[1:4] == ("-m", "pip", "install")
            ):
                pip_cache_scope = str(run.pipeline_id)
            if not isinstance(command, ContainerCommand):
                return await self.execute(command, workspace, on_output, execution_id)
            return await self._docker.execute(
                command,
                workspace,
                on_output,
                execution_id,
                pip_cache_scope=pip_cache_scope,
            )
        return await self._execute_registry_scan(
            command, run, workspace, on_output, execution_id
        )

    async def cleanup_run(self, run_id) -> None:
        await self._docker.cleanup_python_venv(str(run_id))

    @staticmethod
    def _registry_target_for_run(run) -> tuple[str, str, str] | None:
        """Resolve the immutable component registry snapshot used by this run."""
        for stage in run.resolved_definition.stages:
            for step in stage.steps:
                operation = step.operation
                if not isinstance(operation, BuiltInActionReference):
                    continue
                if operation.reference != "container.build@1":
                    continue
                inputs = operation.input_values()
                subscription = str(inputs.get("subscription_id", "")).strip()
                server = (
                    str(inputs.get("login_server", ""))
                    .strip()
                    .rstrip("/")
                    .casefold()
                )
                repository = (
                    str(inputs.get("image_repository", ""))
                    .strip()
                    .strip("/")
                    .casefold()
                )
                if (
                    subscription
                    and re.fullmatch(r"[a-z0-9]{5,50}\.azurecr\.io", server)
                    and re.fullmatch(
                        r"[a-z0-9]+(?:[._-][a-z0-9]+)*(?:/"
                        r"[a-z0-9]+(?:[._-][a-z0-9]+)*)*",
                        repository,
                    )
                ):
                    return subscription, server, repository
                return None
        return None

    async def _execute_registry_scan(
        self, command, run, workspace, on_output, execution_id
    ) -> CommandExecutionResult:
        started_at = datetime.now(UTC)
        if command.image != "aquasec/trivy:0.58.2" or not command.argv:
            return CommandExecutionResult(
                "",
                "execution blocked: Docker socket access is not an authorized "
                "runner capability\n",
                126,
                started_at,
                datetime.now(UTC),
            )
        image_reference = run.output_values().get("image_reference", "")
        registry_target = self._registry_target_for_run(run)
        authorized_reference = False
        if registry_target is not None:
            subscription, login_server, repository = registry_target
            repository_reference = f"{login_server}/{repository}"
            authorized_reference = image_reference.casefold().startswith(
                f"{repository_reference}:"
            ) or image_reference.casefold().startswith(
                f"{repository_reference}@sha256:"
            )
        if (
            command.argv[0] != "image"
            or command.argv[-1] != image_reference
            or not authorized_reference
        ):
            return CommandExecutionResult(
                "",
                "execution blocked: registry image scan target is not authorized\n",
                126,
                started_at,
                datetime.now(UTC),
            )
        registry_name = login_server.split(".", 1)[0]
        login_command = (
            "az",
            "acr",
            "login",
            "--subscription",
            subscription,
            "--name",
            registry_name,
            "--expose-token",
            "--query",
            "accessToken",
            "--output",
            "tsv",
        )
        if sys.platform.startswith("win"):
            az_command = shutil.which("az.cmd")
            if az_command:
                cli_python = Path(az_command).resolve().parent.parent / "python.exe"
                if cli_python.is_file():
                    login_command = (
                        str(cli_python),
                        "-I",
                        "-X",
                        "utf8",
                        "-B",
                        "-m",
                        "azure.cli",
                        *login_command[1:],
                    )
        try:
            login = await asyncio.create_subprocess_exec(
                *login_command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            token_bytes, login_error = await asyncio.wait_for(
                login.communicate(), timeout=self._default_timeout_seconds
            )
        except TimeoutError:
            login.kill()
            await login.wait()
            return CommandExecutionResult(
                "",
                "Azure CLI registry login exceeded the configured timeout\n",
                124,
                started_at,
                datetime.now(UTC),
            )
        except OSError:
            return CommandExecutionResult(
                "", "Azure CLI is unavailable\n", 127, started_at, datetime.now(UTC)
            )
        token = token_bytes.decode(errors="replace").strip()
        if login.returncode != 0 or not token:
            return CommandExecutionResult(
                "",
                SecretRedactor().redact(login_error.decode(errors="replace")),
                login.returncode or 1,
                started_at,
                datetime.now(UTC),
            )
        registry_environment = command.environment + (
            ("TRIVY_USERNAME", "00000000-0000-0000-0000-000000000000"),
            ("TRIVY_PASSWORD", token),
        )
        scan = await self._docker.execute(
            replace(
                command,
                mount_docker_socket=False,
                environment=registry_environment,
            ),
            workspace,
            on_output,
            execution_id,
        )
        if not scan.succeeded:
            return scan
        sbom = await self._docker.execute(
            ContainerCommand(
                image=command.image,
                argv=(
                    "image",
                    "--cache-dir",
                    "/workspace/.sdlc/cache/trivy",
                    "--format",
                    "cyclonedx",
                    "--output",
                    "/workspace/.sdlc/trivy-image-sbom.cdx.json",
                    image_reference,
                ),
                timeout_seconds=command.timeout_seconds,
                shared_cache=command.shared_cache,
                environment=registry_environment,
            ),
            workspace,
            on_output,
            f"{execution_id or 'image-scan'}-sbom",
        )
        return CommandExecutionResult(
            scan.stdout + sbom.stdout,
            scan.stderr + sbom.stderr,
            sbom.exit_code,
            started_at,
            sbom.finished_at,
            stdout_streamed=on_output is not None,
            stderr_streamed=on_output is not None,
            stdout_truncated=scan.stdout_truncated or sbom.stdout_truncated,
            stderr_truncated=scan.stderr_truncated or sbom.stderr_truncated,
        )
