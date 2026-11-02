import asyncio
import base64
import json
import os
import re
import shutil
import sys
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol
from urllib.request import urlopen

from app.core.exceptions import UnsupportedOperationError
from app.domain.common.errors import DomainValidationError
from app.domain.pipelines.definitions import BuiltInActionReference, ContainerCommand
from app.domain.pipelines.paths import validate_dockerfile_directory
from app.domain.runs.models import PipelineRun
from app.domain.runs.status import ExecutionStatus
from app.services.execution.results import CommandExecutionResult
from app.services.execution.security import SecretRedactor
from app.services.execution.stream_capture import BoundedStreamCapture
from app.services.repository_service import RepositoryIntegrationService


class ActionHandler(Protocol):
    async def execute(
        self,
        action: BuiltInActionReference,
        run: PipelineRun,
        workspace: Path,
        on_output: Callable[[str, str], None] | None = None,
    ) -> CommandExecutionResult: ...


class ActionRegistry:
    def __init__(self) -> None:
        self._handlers: dict[str, ActionHandler] = {}

    def register(self, reference: str, handler: ActionHandler) -> None:
        if reference in self._handlers:
            raise ValueError(f"action is already registered: {reference}")
        self._handlers[reference] = handler

    def lookup(self, reference: str) -> ActionHandler:
        try:
            return self._handlers[reference]
        except KeyError as exc:
            raise UnsupportedOperationError(
                f"built-in action is not registered: {reference}"
            ) from exc

    def supports(self, reference: str) -> bool:
        return reference in self._handlers

    def concurrency_target(self, reference: str) -> str | None:
        target = getattr(self.lookup(reference), "concurrency_target", None)
        return target if isinstance(target, str) and target else None


class UnsupportedRunnerAction:
    """Fail closed for actions needing an approved builder or deploy adapter."""

    def __init__(self, reason: str) -> None:
        self._reason = reason

    async def execute(
        self, action, run, workspace, on_output=None
    ) -> CommandExecutionResult:
        now = datetime.now(UTC)
        message = f"execution blocked: {self._reason}\n"
        if on_output is not None:
            on_output("stderr", message)
        return CommandExecutionResult(
            "", message, 126, now, now, stderr_streamed=on_output is not None
        )


class ContainerSourceCheckoutAction:
    """Clone an exact commit inside the restricted LOCAL_DOCKER boundary."""

    def __init__(self, repositories, executor, image: str) -> None:
        self._repositories = repositories
        self._executor = executor
        self._image = image

    async def execute(self, action, run, workspace, on_output=None):
        started_at = datetime.now(UTC)
        if run.repository_id is None or run.source_commit is None:
            return SourceCheckoutAction._failure(
                started_at, "repository and exact source commit are required"
            )
        access = self._repositories.checkout_access(run.repository_id)
        if access.repository.pipeline_id != run.pipeline_id:
            return SourceCheckoutAction._failure(
                started_at, "repository belongs to another pipeline"
            )
        encoded = base64.b64encode(
            f"{access.username}:{access.pat_token}".encode()
        ).decode()
        clone = ContainerCommand(
            self._image,
            (
                "-c",
                "safe.directory=/workspace",
                "clone",
                "--no-checkout",
                access.repository.repository_url,
                ".",
            ),
            timeout_seconds=300,
            environment=(
                ("GIT_CONFIG_COUNT", "1"),
                ("GIT_CONFIG_KEY_0", "http.extraHeader"),
                ("GIT_CONFIG_VALUE_0", f"Authorization: Basic {encoded}"),
            ),
        )
        result = await self._executor.execute(clone, workspace, on_output)
        if not result.succeeded:
            return result
        checkout = ContainerCommand(
            self._image,
            (
                "-c",
                "safe.directory=/workspace",
                "checkout",
                "--detach",
                run.source_commit,
            ),
            timeout_seconds=120,
        )
        return await self._executor.execute(checkout, workspace, on_output)


class SourceCheckoutAction:
    def __init__(self, repositories: RepositoryIntegrationService) -> None:
        self._repositories = repositories

    async def execute(
        self,
        action: BuiltInActionReference,
        run: PipelineRun,
        workspace: Path,
        on_output: Callable[[str, str], None] | None = None,
    ) -> CommandExecutionResult:
        started_at = datetime.now(UTC)
        if run.repository_id is None or run.source_commit is None:
            return self._failure(
                started_at, "repository and exact source commit are required"
            )
        access = self._repositories.checkout_access(run.repository_id)
        if access.repository.pipeline_id != run.pipeline_id:
            return self._failure(started_at, "repository belongs to another pipeline")
        redactor = SecretRedactor(access.pat_token, access.username)
        descriptor, askpass_name = tempfile.mkstemp(
            prefix="sdlc-git-askpass-",
            suffix=".cmd" if os.name == "nt" else ".sh",
        )
        os.close(descriptor)
        askpass = Path(askpass_name)
        if os.name == "nt":
            script = "@echo off\r\necho %GIT_PASSWORD%\r\n"
        else:
            script = (
                "#!/bin/sh\n"
                'case "$1" in *Username*) printf "%s\\n" "$GIT_USERNAME";; '
                '*) printf "%s\\n" "$GIT_PASSWORD";; esac\n'
            )
        askpass.write_text(script, encoding="utf-8")
        askpass.chmod(0o700)
        env = os.environ.copy()
        env.update(
            {
                "GIT_ASKPASS": str(askpass),
                "GIT_TERMINAL_PROMPT": "0",
                "GIT_USERNAME": access.username,
                "GIT_PASSWORD": access.pat_token,
            }
        )
        outputs: list[str] = []
        errors: list[str] = []
        try:
            commands = (
                ("git", "init", "--quiet"),
                ("git", "remote", "add", "origin", access.repository.repository_url),
                (
                    "git",
                    "fetch",
                    "--quiet",
                    "--depth",
                    "1",
                    "origin",
                    run.source_commit,
                ),
                ("git", "checkout", "--quiet", "--detach", "FETCH_HEAD"),
                ("git", "rev-parse", "HEAD"),
            )
            for command in commands:
                result = await self._run(command, workspace, env)
                outputs.append(redactor.redact(result[0]))
                errors.append(redactor.redact(result[1]))
                if on_output is not None:
                    if result[0]:
                        on_output("stdout", redactor.redact(result[0]))
                    if result[1]:
                        on_output("stderr", redactor.redact(result[1]))
                if result[2] != 0:
                    return CommandExecutionResult(
                        stdout="".join(outputs),
                        stderr="".join(errors),
                        exit_code=result[2],
                        started_at=started_at,
                        finished_at=datetime.now(UTC),
                        stdout_streamed=on_output is not None,
                        stderr_streamed=on_output is not None,
                    )
            actual_sha = outputs[-1].strip()
            if actual_sha.lower() != run.source_commit.lower():
                return self._failure(
                    started_at, "checked out commit does not match resolved commit"
                )
            message = f"Checked out {actual_sha}\n"
            if on_output is not None:
                on_output("stdout", message)
            return CommandExecutionResult(
                stdout="".join(outputs) + message,
                stderr="".join(errors),
                exit_code=0,
                started_at=started_at,
                finished_at=datetime.now(UTC),
                stdout_streamed=on_output is not None,
                stderr_streamed=on_output is not None,
            )
        finally:
            askpass.unlink(missing_ok=True)
            env["GIT_PASSWORD"] = ""

    @staticmethod
    async def _run(
        argv: tuple[str, ...], workspace: Path, env: dict[str, str]
    ) -> tuple[str, str, int]:
        try:
            process = await asyncio.create_subprocess_exec(
                *argv,
                cwd=workspace,
                env=env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError as exc:
            return "", f"git process failed to start: {exc}\n", 127
        stdout, stderr = await process.communicate()
        return (
            stdout.decode(errors="replace"),
            stderr.decode(errors="replace"),
            process.returncode or 0,
        )

    @staticmethod
    def _failure(started_at: datetime, message: str) -> CommandExecutionResult:
        return CommandExecutionResult(
            stdout="",
            stderr=message,
            exit_code=1,
            started_at=started_at,
            finished_at=datetime.now(UTC),
        )


async def _command(
    argv: tuple[str, ...],
    *,
    outputs: tuple[tuple[str, str], ...] = (),
    on_output: Callable[[str, str], None] | None = None,
    timeout_seconds: int | None = None,
    cwd: Path | None = None,
) -> CommandExecutionResult:
    started_at = datetime.now(UTC)
    stdout_capture = BoundedStreamCapture(262_144)
    stderr_capture = BoundedStreamCapture(262_144)
    try:
        command = argv
        process_environment = None
        if argv and argv[0] == "az":
            process_environment = os.environ.copy()
            process_environment.update(
                {
                    "AZURE_CORE_NO_COLOR": "true",
                    "NO_COLOR": "1",
                    "TERM": "dumb",
                }
            )
        if argv and argv[0] == "az" and sys.platform.startswith("win"):
            az_command = shutil.which("az.cmd")
            if az_command:
                cli_python = Path(az_command).resolve().parent.parent / "python.exe"
                if cli_python.is_file():
                    command = (
                        str(cli_python),
                        "-I",
                        "-X",
                        "utf8",
                        "-B",
                        "-m",
                        "azure.cli",
                        *argv[1:],
                    )
        process = await asyncio.create_subprocess_exec(
            *command,
            cwd=str(cwd) if cwd is not None else None,
            env=process_environment,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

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

        try:
            await asyncio.wait_for(
                asyncio.gather(
                    consume(process.stdout, "stdout", stdout_capture),
                    consume(process.stderr, "stderr", stderr_capture),
                    process.wait(),
                ),
                timeout=timeout_seconds,
            )
        except TimeoutError:
            process.kill()
            await process.wait()
            return CommandExecutionResult(
                stdout=stdout_capture.text(),
                stderr="Command exceeded the configured timeout",
                exit_code=124,
                started_at=started_at,
                finished_at=datetime.now(UTC),
                stdout_truncated=stdout_capture.truncated,
                stderr_truncated=stderr_capture.truncated,
            )
    except OSError as exc:
        return CommandExecutionResult(
            stdout="",
            stderr=str(exc),
            exit_code=None,
            started_at=started_at,
            finished_at=datetime.now(UTC),
        )
    return CommandExecutionResult(
        stdout=stdout_capture.text(),
        stderr=stderr_capture.text(),
        exit_code=process.returncode,
        started_at=started_at,
        finished_at=datetime.now(UTC),
        outputs=outputs if process.returncode == 0 else (),
        stdout_streamed=on_output is not None,
        stderr_streamed=on_output is not None,
        stdout_truncated=stdout_capture.truncated,
        stderr_truncated=stderr_capture.truncated,
    )


class DockerWorkspacePath:
    def __init__(self, volume_name: str | None) -> None:
        self._volume_name = volume_name

    async def resolve(self, workspace: Path) -> tuple[Path | None, str | None]:
        if not self._volume_name:
            return workspace.resolve(), None
        result = await _command(
            (
                "docker",
                "volume",
                "inspect",
                "--format",
                "{{.Mountpoint}}",
                self._volume_name,
            )
        )
        if not result.succeeded:
            return None, result.stderr or "Docker workspace volume inspection failed"
        mountpoint = result.stdout.strip()
        if not mountpoint.startswith("/") or "\n" in mountpoint:
            return None, "Docker returned an invalid workspace volume mountpoint"
        return Path(mountpoint) / workspace.name, None


class ContainerBuildAction:
    """Builds the application Dockerfile from the exact checked-out workspace."""

    def __init__(
        self,
        workspace_volume: str | None,
        acr_login_server: str | None,
        acr_repository: str | None,
    ) -> None:
        # Build context is client-visible. Daemon-visible volume paths are
        # reserved for docker-run bind mounts in DockerContainerExecutor.
        self._workspace_volume = workspace_volume
        self._server = (acr_login_server or "").rstrip("/")
        self._repository = (acr_repository or "").strip("/")

    async def execute(
        self,
        action,
        run: PipelineRun,
        workspace: Path,
        on_output: Callable[[str, str], None] | None = None,
    ) -> CommandExecutionResult:
        started_at = datetime.now(UTC)
        try:
            directory = validate_dockerfile_directory(
                str(action.input_values().get("directory", "."))
            )
            workspace_root = workspace.resolve()
            context = (
                workspace_root
                if directory == "."
                else (workspace_root / directory).resolve()
            )
            context.relative_to(workspace_root)
            dockerfile = (context / "Dockerfile").resolve()
            dockerfile.relative_to(workspace_root)
        except (DomainValidationError, ValueError):
            return SourceCheckoutAction._failure(
                started_at,
                "Dockerfile directory escapes the run workspace",
            )
        if not dockerfile.is_file():
            location = (
                "/workspace/Dockerfile"
                if directory == "."
                else f"/workspace/{directory}/Dockerfile"
            )
            return SourceCheckoutAction._failure(
                started_at,
                f"application Dockerfile was not found at {location}",
            )
        prefix = (
            f"{self._server}/{self._repository}"
            if self._server and self._repository
            else f"sdlc-local/{run.pipeline_id}"
        )
        source_suffix = (run.source_commit or "unknown")[:12]
        run_identity = str(run.id).replace("-", "")
        image_reference = f"{prefix}:{source_suffix}-{run_identity}"
        command = (
            "docker",
            "build",
            "--file",
            str(dockerfile),
            "--tag",
            image_reference,
            str(context),
        )
        outputs = (
            ("image_ref", image_reference),
            ("image_reference", image_reference),
        )
        if on_output is None:
            return await _command(command, outputs=outputs)
        return await _command(command, outputs=outputs, on_output=on_output)


class AcrTaskBuildAction:
    """Build and publish an OCI image with an isolated Azure ACR quick task."""

    def __init__(
        self,
        subscription_id: str | None,
        acr_login_server: str | None,
        acr_repository: str | None,
        timeout_seconds: int = 3600,
        registry_resolver=None,
    ) -> None:
        self._subscription = (subscription_id or "").strip()
        self._server = (acr_login_server or "").strip().rstrip("/").casefold()
        self._repository = (acr_repository or "").strip("/").casefold()
        self._timeout_seconds = timeout_seconds
        self._registry_resolver = registry_resolver

    def _registry_name(self) -> str | None:
        match = re.fullmatch(r"([a-z0-9]{5,50})\.azurecr\.io", self._server)
        return match.group(1) if match else None

    @staticmethod
    def _context_ignore(_directory: str, names: list[str]) -> set[str]:
        """Exclude runner-generated files before Azure CLI packs the context.

        The LOCAL_DOCKER worker creates a Linux virtualenv under ``.sdlc``.
        On Windows that contains Unix symlinks which Azure CLI cannot stat while
        creating its upload tarball. These files are execution evidence/cache,
        never Docker build inputs.
        """
        excluded = {
            ".git",
            ".sdlc",
            ".venv",
            "venv",
            "node_modules",
            "__pycache__",
            ".pytest_cache",
            ".mypy_cache",
            ".ruff_cache",
        }
        return {name for name in names if name.casefold() in excluded}

    async def execute(self, action, run, workspace, on_output=None):
        started_at = datetime.now(UTC)
        subscription = self._subscription
        server = self._server
        repository = self._repository
        inputs = action.input_values()
        if inputs.get("subscription_id"):
            subscription = str(inputs["subscription_id"]).strip()
            server = str(inputs.get("login_server", "")).strip().casefold()
            repository = str(inputs.get("image_repository", "")).strip("/").casefold()
        elif self._registry_resolver is not None:
            target = self._registry_resolver(run.pipeline_id)
            subscription = str(target["subscription_id"]).strip()
            server = str(target["login_server"]).strip().rstrip("/").casefold()
            repository = str(target["image_repository"]).strip("/").casefold()
        match = re.fullmatch(r"([a-z0-9]{5,50})\.azurecr\.io", server)
        registry_name = match.group(1) if match else None
        if not subscription or not registry_name or not repository:
            return SourceCheckoutAction._failure(
                started_at, "authorized ACR Tasks build target is not configured"
            )
        try:
            directory = validate_dockerfile_directory(
                str(action.input_values().get("directory", "."))
            )
            workspace_root = workspace.resolve()
            context = (
                workspace_root
                if directory == "."
                else (workspace_root / directory).resolve()
            )
            context.relative_to(workspace_root)
            dockerfile = (context / "Dockerfile").resolve()
            dockerfile.relative_to(context)
        except (DomainValidationError, ValueError):
            return SourceCheckoutAction._failure(
                started_at, "Dockerfile directory escapes the run workspace"
            )
        if not dockerfile.is_file():
            return SourceCheckoutAction._failure(
                started_at, "application Dockerfile was not found in the build context"
            )
        source_suffix = (run.source_commit or "unknown")[:12].casefold()
        run_identity = str(run.id).replace("-", "").casefold()
        tag = f"{source_suffix}-{run_identity}"
        repository_tag = f"{repository}:{tag}"
        image_reference = f"{server}/{repository_tag}"
        outputs = (
            ("image_ref", image_reference),
            ("image_reference", image_reference),
        )
        with tempfile.TemporaryDirectory(prefix="orvion-acr-context-") as tmp:
            clean_context = Path(tmp) / "context"
            shutil.copytree(
                context,
                clean_context,
                ignore=self._context_ignore,
            )
            clean_dockerfile = clean_context / "Dockerfile"
            if not clean_dockerfile.is_file():
                return SourceCheckoutAction._failure(
                    started_at, "Dockerfile was not copied into the ACR build context"
                )
            command = (
                "az",
                "acr",
                "build",
                "--subscription",
                subscription,
                "--registry",
                registry_name,
                "--image",
                repository_tag,
                "--file",
                str(clean_dockerfile),
                str(clean_context),
            )
            return await _command(
                command,
                outputs=outputs,
                on_output=on_output,
                timeout_seconds=self._timeout_seconds,
                # Keep Azure CLI out of both the Orvion process directory and
                # the disposable archive directory. The configured "." is the
                # checked-out application workspace, never the platform repo.
                cwd=workspace_root,
            )


class AcrRegistryPublishAction:
    """Verify the ACR-published tag and capture its immutable sha256 digest."""

    def __init__(
        self,
        subscription_id: str | None,
        acr_login_server: str | None,
        acr_repository: str | None,
        timeout_seconds: int = 60,
        registry_resolver=None,
    ) -> None:
        self._subscription = (subscription_id or "").strip()
        self._server = (acr_login_server or "").strip().rstrip("/").casefold()
        self._repository = (acr_repository or "").strip("/").casefold()
        self._timeout_seconds = timeout_seconds
        self._registry_resolver = registry_resolver

    async def execute(self, action, run, workspace, on_output=None):
        started_at = datetime.now(UTC)
        subscription = self._subscription
        server = self._server
        repository = self._repository
        inputs = action.input_values()
        if inputs.get("subscription_id"):
            subscription = str(inputs["subscription_id"]).strip()
            server = str(inputs.get("login_server", "")).strip().casefold()
            repository = str(inputs.get("image_repository", "")).strip("/").casefold()
        elif self._registry_resolver is not None:
            target = self._registry_resolver(run.pipeline_id)
            subscription = str(target["subscription_id"]).strip()
            server = str(target["login_server"]).strip().rstrip("/").casefold()
            repository = str(target["image_repository"]).strip("/").casefold()
        operation = str(action.input_values().get("operation", "publish"))
        if operation == "digest":
            digest = run.output_values().get("image_digest")
            if not digest:
                return SourceCheckoutAction._failure(
                    started_at, "published image digest is missing"
                )
            return CommandExecutionResult(
                f"Immutable image: {digest}\n", "", 0, started_at, datetime.now(UTC)
            )
        if not subscription or not server or not repository:
            return SourceCheckoutAction._failure(
                started_at, "authorized ACR publish target is not configured"
            )
        image_reference = run.output_values().get("image_reference", "")
        prefix = f"{server}/{repository}:"
        if not image_reference.startswith(prefix):
            return SourceCheckoutAction._failure(
                started_at,
                "built image reference does not match the configured ACR repository",
            )
        registry_name = server.split(".", 1)[0]
        repository_tag = image_reference[len(server) + 1 :]
        result = await _command(
            (
                "az",
                "acr",
                "repository",
                "show",
                "--subscription",
                subscription,
                "--name",
                registry_name,
                "--image",
                repository_tag,
                "--query",
                "digest",
                "--output",
                "tsv",
            ),
            on_output=None,
            timeout_seconds=self._timeout_seconds,
        )
        if not result.succeeded:
            if on_output is not None and result.stderr:
                on_output("stderr", result.stderr)
            return result
        digest = result.stdout.strip().casefold()
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
            return SourceCheckoutAction._failure(
                started_at, "ACR returned an invalid immutable image digest"
            )
        immutable = f"{server}/{repository}@{digest}"
        message = f"Published immutable image: {immutable}\n"
        if on_output is not None:
            on_output("stdout", message)
        return CommandExecutionResult(
            message,
            "",
            0,
            started_at,
            datetime.now(UTC),
            outputs=(("image_digest", immutable),),
            stdout_streamed=on_output is not None,
        )


def _azure_not_configured(started_at: datetime) -> CommandExecutionResult:
    return CommandExecutionResult(
        stdout="",
        stderr="",
        exit_code=0,
        started_at=started_at,
        finished_at=datetime.now(UTC),
        skipped=True,
    )


class RegistryPublishAction:
    """Publishes the previously built image and records its immutable digest."""

    def __init__(
        self, acr_login_server: str | None, acr_repository: str | None = None
    ) -> None:
        self._server = (acr_login_server or "").rstrip("/")
        self._repository = (acr_repository or "").strip("/")

    async def execute(
        self,
        action,
        run: PipelineRun,
        workspace: Path,
        on_output: Callable[[str, str], None] | None = None,
    ) -> CommandExecutionResult:
        started_at = datetime.now(UTC)
        if not self._server or not self._repository:
            return _azure_not_configured(started_at)
        operation = str(action.input_values().get("operation", "publish"))
        if operation == "digest":
            digest = run.output_values().get("image_digest")
            if not digest:
                return SourceCheckoutAction._failure(
                    started_at, "published image digest is missing"
                )
            return CommandExecutionResult(
                stdout=f"Immutable image: {digest}\n",
                stderr="",
                exit_code=0,
                started_at=started_at,
                finished_at=datetime.now(UTC),
            )
        image_reference = run.output_values().get("image_reference")
        if not image_reference:
            return SourceCheckoutAction._failure(
                started_at, "built image reference is missing"
            )
        if not image_reference.startswith(f"{self._server}/{self._repository}:"):
            return SourceCheckoutAction._failure(
                started_at,
                "built image reference does not match the configured ACR repository",
            )
        registry_name = self._server.split(".", 1)[0]
        login = await _command(
            ("az", "acr", "login", "--name", registry_name, "--output", "none"),
            on_output=on_output,
        )
        if not login.succeeded:
            return login
        pushed = await _command(
            ("docker", "push", image_reference), on_output=on_output
        )
        if not pushed.succeeded:
            return pushed
        inspect = await _command(
            (
                "docker",
                "image",
                "inspect",
                "--format",
                "{{json .RepoDigests}}",
                image_reference,
            ),
            on_output=on_output,
        )
        if not inspect.succeeded:
            return inspect
        try:
            digests = json.loads(inspect.stdout.strip())
            immutable = next(
                item
                for item in digests
                if item.startswith(f"{self._server}/") and "@sha256:" in item
            )
        except (ValueError, TypeError, StopIteration):
            return SourceCheckoutAction._failure(
                started_at, "published image digest could not be determined"
            )
        publish_message = f"\nPublished immutable image: {immutable}\n"
        if on_output is not None:
            on_output("stdout", publish_message)
        return CommandExecutionResult(
            stdout=pushed.stdout + publish_message,
            stderr=pushed.stderr,
            exit_code=0,
            started_at=started_at,
            finished_at=datetime.now(UTC),
            outputs=(("image_digest", immutable),),
            stdout_streamed=on_output is not None,
            stderr_streamed=on_output is not None,
            stdout_truncated=pushed.stdout_truncated,
            stderr_truncated=pushed.stderr_truncated,
        )


class AzureContainerAppDeployAction:
    def __init__(
        self,
        resource_group: str | None,
        app_name: str | None,
        health_url: str | None,
    ) -> None:
        self._group = resource_group or ""
        self._app = app_name or ""
        self._health_url = health_url or ""

    @property
    def concurrency_target(self) -> str | None:
        if not self._group or not self._app:
            return None
        return (
            f"azure-container-app:dev:{self._group.casefold()}:{self._app.casefold()}"
        )

    async def execute(
        self,
        action,
        run: PipelineRun,
        workspace: Path,
        on_output: Callable[[str, str], None] | None = None,
    ) -> CommandExecutionResult:
        started_at = datetime.now(UTC)
        operation = str(action.input_values().get("operation", "deploy"))
        digest = run.output_values().get("image_digest")
        if not self._group or not self._app:
            return _azure_not_configured(started_at)
        if any(
            stage.stage_definition_id == "push_image_acr"
            and stage.status is ExecutionStatus.SKIPPED
            for stage in run.stages
        ):
            return _azure_not_configured(started_at)
        if not digest:
            return SourceCheckoutAction._failure(
                started_at, "immutable published image digest is missing"
            )
        if operation == "precheck":
            return CommandExecutionResult(
                "DEV deployment configuration is valid\n",
                "",
                0,
                started_at,
                datetime.now(UTC),
            )
        if operation == "deploy":
            result = await _command(
                (
                    "az",
                    "containerapp",
                    "update",
                    "--resource-group",
                    self._group,
                    "--name",
                    self._app,
                    "--image",
                    digest,
                    "--query",
                    "properties.latestRevisionName",
                    "--output",
                    "tsv",
                ),
                on_output=on_output,
            )
            if not result.succeeded:
                return result
            revision_name = result.stdout.strip()
            if not revision_name:
                return SourceCheckoutAction._failure(
                    started_at, "Azure did not return the deployed revision name"
                )
            return CommandExecutionResult(
                result.stdout,
                result.stderr,
                0,
                started_at,
                datetime.now(UTC),
                outputs=(("revision_name", revision_name),),
                stdout_streamed=result.stdout_streamed,
                stderr_streamed=result.stderr_streamed,
                stdout_truncated=result.stdout_truncated,
                stderr_truncated=result.stderr_truncated,
            )
        if operation in {"revision", "status"}:
            revision_name = run.output_values().get("revision_name")
            if not revision_name:
                return SourceCheckoutAction._failure(
                    started_at, "run-specific deployed revision name is missing"
                )
            result = await _command(
                (
                    "az",
                    "containerapp",
                    "revision",
                    "show",
                    "--resource-group",
                    self._group,
                    "--name",
                    self._app,
                    "--revision",
                    revision_name,
                    "--output",
                    "json",
                ),
                on_output=on_output,
            )
            if not result.succeeded:
                return result
            try:
                revision = json.loads(result.stdout)
            except ValueError:
                return SourceCheckoutAction._failure(
                    started_at, "Azure returned invalid revision status"
                )
            if not revision:
                return SourceCheckoutAction._failure(
                    started_at, "Azure returned no matching revision"
                )
            returned_name = str(revision.get("name", ""))
            if returned_name != revision_name:
                return SourceCheckoutAction._failure(
                    started_at,
                    "Azure returned a different revision than this run deployed",
                )
            properties = revision.get("properties") or {}
            state = properties.get("runningState", revision.get("state"))
            unhealthy = operation == "status" and state not in {
                "Running",
                "Healthy",
            }
            if unhealthy:
                return SourceCheckoutAction._failure(
                    started_at, "new Container App revision is not healthy/running"
                )
            return CommandExecutionResult(
                result.stdout,
                result.stderr,
                0,
                started_at,
                datetime.now(UTC),
                outputs=(("revision_name", revision_name),),
                stdout_streamed=result.stdout_streamed,
                stderr_streamed=result.stderr_streamed,
                stdout_truncated=result.stdout_truncated,
                stderr_truncated=result.stderr_truncated,
            )
        if operation == "health":
            revision_name = run.output_values().get("revision_name")
            if not revision_name:
                return SourceCheckoutAction._failure(
                    started_at, "run-specific deployed revision name is missing"
                )
            revision = await self.execute(
                BuiltInActionReference(
                    action.action_name,
                    action.action_version,
                    inputs=(("operation", "status"),),
                ),
                run,
                workspace,
                on_output,
            )
            if not revision.succeeded:
                return revision
            if not self._health_url:
                return CommandExecutionResult(
                    f"Revision {revision_name} is healthy; no application health URL "
                    "is configured\n",
                    "",
                    0,
                    started_at,
                    datetime.now(UTC),
                )
            try:
                response = await asyncio.to_thread(urlopen, self._health_url, None, 15)
                status = response.status
                response.close()
            except Exception as exc:
                return SourceCheckoutAction._failure(
                    started_at, f"application health check failed: {exc}"
                )
            return CommandExecutionResult(
                f"Health endpoint returned HTTP {status}\n",
                "",
                0 if 200 <= status < 400 else 1,
                started_at,
                datetime.now(UTC),
            )
        return SourceCheckoutAction._failure(
            started_at, f"unsupported deployment operation: {operation}"
        )
