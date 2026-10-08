import asyncio
import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol
from urllib.request import urlopen

from app.core.exceptions import UnsupportedOperationError
from app.domain.common.errors import DomainValidationError
from app.domain.pipelines.definitions import BuiltInActionReference
from app.domain.pipelines.paths import validate_dockerfile_directory
from app.domain.runs.models import PipelineRun
from app.services.execution.results import CommandExecutionResult
from app.services.repository_service import RepositoryIntegrationService


class ActionHandler(Protocol):
    async def execute(
        self, action: BuiltInActionReference, run: PipelineRun, workspace: Path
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


class SecretRedactor:
    def __init__(self, *secrets: str) -> None:
        self._secrets = tuple(
            sorted((value for value in secrets if value), key=len, reverse=True)
        )

    def redact(self, value: str) -> str:
        for secret in self._secrets:
            value = value.replace(secret, "***")
        return value


class SourceCheckoutAction:
    def __init__(self, repositories: RepositoryIntegrationService) -> None:
        self._repositories = repositories

    async def execute(
        self, action: BuiltInActionReference, run: PipelineRun, workspace: Path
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
                if result[2] != 0:
                    return CommandExecutionResult(
                        stdout="".join(outputs),
                        stderr="".join(errors),
                        exit_code=result[2],
                        started_at=started_at,
                        finished_at=datetime.now(UTC),
                    )
            actual_sha = outputs[-1].strip()
            if actual_sha.lower() != run.source_commit.lower():
                return self._failure(
                    started_at, "checked out commit does not match resolved commit"
                )
            return CommandExecutionResult(
                stdout=f"Checked out {actual_sha}\n",
                stderr="".join(errors),
                exit_code=0,
                started_at=started_at,
                finished_at=datetime.now(UTC),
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
    argv: tuple[str, ...], *, outputs: tuple[tuple[str, str], ...] = ()
) -> CommandExecutionResult:
    started_at = datetime.now(UTC)
    try:
        process = await asyncio.create_subprocess_exec(
            *argv,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await process.communicate()
    except OSError as exc:
        return CommandExecutionResult(
            stdout="",
            stderr=str(exc),
            exit_code=None,
            started_at=started_at,
            finished_at=datetime.now(UTC),
        )
    return CommandExecutionResult(
        stdout=stdout.decode(errors="replace"),
        stderr=stderr.decode(errors="replace"),
        exit_code=process.returncode,
        started_at=started_at,
        finished_at=datetime.now(UTC),
        outputs=outputs if process.returncode == 0 else (),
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
        self, action, run: PipelineRun, workspace: Path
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
        image_reference = f"{prefix}:{source_suffix}-{str(run.id)[:8]}"
        return await _command(
            (
                "docker",
                "build",
                "--file",
                str(dockerfile),
                "--tag",
                image_reference,
                str(context),
            ),
            outputs=(("image_reference", image_reference),),
        )


class RegistryPublishAction:
    """Publishes the previously built image and records its immutable digest."""

    def __init__(self, acr_login_server: str | None) -> None:
        self._server = (acr_login_server or "").rstrip("/")

    async def execute(
        self, action, run: PipelineRun, workspace: Path
    ) -> CommandExecutionResult:
        started_at = datetime.now(UTC)
        image_reference = run.output_values().get("image_reference")
        if not image_reference:
            return SourceCheckoutAction._failure(
                started_at, "built image reference is missing"
            )
        if not self._server or not image_reference.startswith(f"{self._server}/"):
            return SourceCheckoutAction._failure(
                started_at,
                "ACR_LOGIN_SERVER and ACR_REPOSITORY must be configured",
            )
        registry_name = self._server.split(".", 1)[0]
        login = await _command(
            ("az", "acr", "login", "--name", registry_name, "--output", "none")
        )
        if not login.succeeded:
            return login
        pushed = await _command(("docker", "push", image_reference))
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
            )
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
        return CommandExecutionResult(
            stdout=pushed.stdout + f"\nPublished immutable image: {immutable}\n",
            stderr=pushed.stderr,
            exit_code=0,
            started_at=started_at,
            finished_at=datetime.now(UTC),
            outputs=(("image_digest", immutable),),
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

    async def execute(
        self, action, run: PipelineRun, workspace: Path
    ) -> CommandExecutionResult:
        started_at = datetime.now(UTC)
        operation = str(action.input_values().get("operation", "deploy"))
        digest = run.output_values().get("image_digest")
        if not self._group or not self._app:
            return SourceCheckoutAction._failure(
                started_at, "DEV Azure Container App configuration is incomplete"
            )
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
            return await _command(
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
                    "--output",
                    "none",
                )
            )
        if operation in {"revision", "status"}:
            query = "[?properties.active].{name:name,state:properties.runningState}|[0]"
            result = await _command(
                (
                    "az",
                    "containerapp",
                    "revision",
                    "list",
                    "--resource-group",
                    self._group,
                    "--name",
                    self._app,
                    "--query",
                    query,
                    "--output",
                    "json",
                )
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
                    started_at, "Azure returned no active revision"
                )
            unhealthy = operation == "status" and revision.get("state") not in {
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
                outputs=(("revision_name", str(revision.get("name", ""))),),
            )
        if operation == "health":
            if not self._health_url:
                return CommandExecutionResult(
                    "No application health URL is configured; health check skipped\n",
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
