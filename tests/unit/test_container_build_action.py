import asyncio
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.domain.pipelines.definitions import BuiltInActionReference
from app.services.execution import actions
from app.services.execution.actions import (
    AcrRegistryPublishAction,
    AcrTaskBuildAction,
    AzureContainerAppDeployAction,
    ContainerBuildAction,
    RegistryPublishAction,
)
from app.services.execution.docker import DockerContainerExecutor


def test_windows_azure_cli_streams_acr_logs_in_utf8(monkeypatch) -> None:
    stdout = AsyncMock()
    stdout.read.side_effect = ["✓ image layer complete\n".encode(), b""]
    stderr = AsyncMock()
    stderr.read.side_effect = [b"", b""]
    process = AsyncMock()
    process.stdout = stdout
    process.stderr = stderr
    process.returncode = 0
    process.wait = AsyncMock(return_value=0)
    create = AsyncMock(return_value=process)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", create)
    monkeypatch.setattr(actions, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(actions.shutil, "which", lambda _name: "C:/Azure/az.cmd")
    monkeypatch.setattr(actions.Path, "is_file", lambda _path: True)

    result = asyncio.run(actions._command(("az", "acr", "build")))

    assert result.succeeded
    assert create.await_args.args[1:6] == ("-I", "-X", "utf8", "-B", "-m")
    environment = create.await_args.kwargs["env"]
    assert environment["AZURE_CORE_NO_COLOR"] == "true"
    assert environment["NO_COLOR"] == "1"


def _action(directory: str) -> BuiltInActionReference:
    return BuiltInActionReference(
        "container.build",
        "1",
        inputs=(("directory", directory),),
    )


@pytest.mark.parametrize("directory", [".", "backend", "services/orders"])
def test_container_build_uses_backend_visible_configured_directory(
    tmp_path, run_factory, monkeypatch, directory
) -> None:
    workspace = tmp_path / "run-id"
    context = workspace if directory == "." else workspace / directory
    context.mkdir(parents=True)
    (context / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    captured = []

    async def command(argv, *, outputs=()):
        captured.append((argv, outputs))
        started = actions.datetime.now(actions.UTC)
        return actions.CommandExecutionResult(
            "", "", 0, started, started, outputs=outputs
        )

    monkeypatch.setattr(actions, "_command", command)
    result = asyncio.run(
        ContainerBuildAction("devsecops-pipeline-workspaces", None, None).execute(
            _action(directory), run_factory(), workspace
        )
    )

    assert result.succeeded
    argv = captured[0][0]
    assert argv[0:2] == ("docker", "build")
    assert argv[3] == str((context / "Dockerfile").resolve())
    assert argv[-1] == str(context.resolve())
    assert "/var/lib/docker/volumes/" not in " ".join(argv)
    assert all("volume" not in value for value in argv)


@pytest.mark.parametrize("directory", ["../backend", "/opt/app", "C:\\backend"])
def test_container_build_rejects_unsafe_directory(
    tmp_path, run_factory, directory
) -> None:
    workspace = tmp_path / "run-id"
    workspace.mkdir()
    result = asyncio.run(
        ContainerBuildAction(None, None, None).execute(
            _action(directory), run_factory(), workspace
        )
    )
    assert not result.succeeded
    assert "workspace" in result.stderr


def test_docker_run_volume_mount_still_uses_daemon_visible_path(
    tmp_path, monkeypatch
) -> None:
    workspace = tmp_path / "run-id"
    workspace.mkdir()
    process = AsyncMock()
    process.communicate.return_value = (
        b"/var/lib/docker/volumes/pipeline/_data\n",
        b"",
    )
    process.returncode = 0
    create = AsyncMock(return_value=process)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", create)

    mount, error = asyncio.run(DockerContainerExecutor("pipeline")._mount(workspace))

    assert error is None
    assert mount == (
        "type=bind,src="
        f"{PurePosixPath('/var/lib/docker/volumes/pipeline/_data') / workspace.name}"
        ",dst=/workspace"
    )


def test_same_commit_uses_different_run_specific_image_tags(
    tmp_path, run_factory, monkeypatch
) -> None:
    workspace = tmp_path / "run-id"
    workspace.mkdir()
    (workspace / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    references = []

    async def command(argv, *, outputs=()):
        references.append(dict(outputs)["image_reference"])
        started = actions.datetime.now(actions.UTC)
        return actions.CommandExecutionResult(
            "", "", 0, started, started, outputs=outputs
        )

    monkeypatch.setattr(actions, "_command", command)
    action = ContainerBuildAction(None, None, None)
    first = run_factory()
    second = run_factory()
    asyncio.run(action.execute(_action("."), first, workspace))
    asyncio.run(action.execute(_action("."), second, workspace))

    assert first.source_commit == second.source_commit
    assert references[0] != references[1]
    assert str(first.id).replace("-", "") in references[0]
    assert str(second.id).replace("-", "") in references[1]


def test_deployment_verifies_the_revision_created_by_that_run(
    tmp_path, run_factory, monkeypatch
) -> None:
    commands = []

    async def command(argv, *, outputs=(), on_output=None):
        commands.append(argv)
        started = actions.datetime.now(actions.UTC)
        if "update" in argv:
            stdout = "orders--run-specific\n"
        else:
            stdout = (
                '{"name":"orders--run-specific",'
                '"properties":{"runningState":"Running"}}'
            )
        return actions.CommandExecutionResult(
            stdout, "", 0, started, started, outputs=outputs
        )

    monkeypatch.setattr(actions, "_command", command)
    handler = AzureContainerAppDeployAction("dev-rg", "orders", None)
    run = run_factory().with_outputs((("image_digest", "registry/orders@sha256:abc"),))
    deploy = asyncio.run(
        handler.execute(
            BuiltInActionReference(
                "azure.container-app.deploy", "1", (("operation", "deploy"),)
            ),
            run,
            tmp_path,
        )
    )
    run = run.with_outputs(deploy.outputs)
    status = asyncio.run(
        handler.execute(
            BuiltInActionReference(
                "azure.container-app.deploy", "1", (("operation", "status"),)
            ),
            run,
            tmp_path,
        )
    )

    assert deploy.outputs == (("revision_name", "orders--run-specific"),)
    assert status.succeeded
    assert "--revision" in commands[1]
    assert commands[1][commands[1].index("--revision") + 1] == "orders--run-specific"
    assert "list" not in commands[1]


def test_missing_azure_configuration_returns_skipped(tmp_path, run_factory) -> None:
    run = run_factory()
    deploy = AzureContainerAppDeployAction(None, None, None)
    publish = RegistryPublishAction(None, None)

    deploy_result = asyncio.run(
        deploy.execute(
            BuiltInActionReference(
                "azure.container-app.deploy", "1", (("operation", "precheck"),)
            ),
            run,
            tmp_path,
        )
    )
    publish_result = asyncio.run(
        publish.execute(
            BuiltInActionReference("registry.publish", "1"), run, tmp_path
        )
    )

    assert deploy_result.skipped is True
    assert publish_result.skipped is True
    assert deploy_result.exit_code == publish_result.exit_code == 0
    assert "not configured" in deploy_result.stdout


def test_configured_azure_operational_failure_is_not_skipped(
    tmp_path, run_factory, monkeypatch
) -> None:
    async def failed_command(argv, *, outputs=(), on_output=None):
        started = actions.datetime.now(actions.UTC)
        return actions.CommandExecutionResult("", "az failed", 8, started, started)

    monkeypatch.setattr(actions, "_command", failed_command)
    handler = AzureContainerAppDeployAction("dev-rg", "orders", None)
    run = run_factory().with_outputs(
        (("image_digest", "registry/orders@sha256:abc"),)
    )

    result = asyncio.run(
        handler.execute(
            BuiltInActionReference(
                "azure.container-app.deploy", "1", (("operation", "deploy"),)
            ),
            run,
            tmp_path,
        )
    )

    assert result.skipped is False
    assert result.exit_code == 8


@pytest.mark.parametrize(
    ("directory", "dockerfile_body"),
    [
        (".", "FROM python:3.12\nEXPOSE 9000\n"),
        ("services/qaops", "FROM python:3.12\nEXPOSE 9100\n"),
    ],
)
def test_acr_task_build_archives_configured_application_directory(
    tmp_path, run_factory, monkeypatch, directory, dockerfile_body
) -> None:
    workspace = tmp_path / "run-id"
    context = workspace if directory == "." else workspace / directory
    context.mkdir(parents=True)
    (context / "Dockerfile").write_text(dockerfile_body, encoding="utf-8")
    platform_directory = tmp_path / "orvion-platform"
    platform_directory.mkdir()
    (platform_directory / "Dockerfile").write_text(
        "FROM python:3.12\nEXPOSE 8000\n", encoding="utf-8"
    )
    monkeypatch.chdir(platform_directory)
    captured = []

    async def command(
        argv, *, outputs=(), on_output=None, timeout_seconds=None, cwd=None
    ):
        archived_context = Path(argv[-1])
        captured.append(
            (
                argv,
                outputs,
                archived_context,
                (archived_context / "Dockerfile").read_text(),
                cwd,
            )
        )
        assert timeout_seconds == 3600
        started = actions.datetime.now(actions.UTC)
        return actions.CommandExecutionResult(
            "", "", 0, started, started, outputs=outputs
        )

    monkeypatch.setattr(actions, "_command", command)
    result = asyncio.run(
        AcrTaskBuildAction(
            "subscription-id", "orviondev.azurecr.io", "orvion/backend"
        ).execute(_action(directory), run_factory(), workspace)
    )

    assert result.succeeded
    argv = captured[0][0]
    assert argv[:3] == ("az", "acr", "build")
    assert "docker" not in argv
    assert "--subscription" in argv
    assert Path(argv[-1]).is_absolute()
    dockerfile_argument = Path(argv[argv.index("--file") + 1])
    assert dockerfile_argument == captured[0][2] / "Dockerfile"
    assert dockerfile_argument.is_absolute()
    assert captured[0][2] != workspace
    assert captured[0][3] == dockerfile_body
    assert captured[0][4] == workspace.resolve()
    assert dict(captured[0][1])["image_reference"].startswith(
        "orviondev.azurecr.io/orvion/backend:"
    )


@pytest.mark.parametrize("directory", [".", "services/qaops"])
def test_acr_task_build_fails_when_application_dockerfile_is_missing(
    tmp_path, run_factory, monkeypatch, directory
) -> None:
    workspace = tmp_path / "run-id"
    context = workspace if directory == "." else workspace / directory
    context.mkdir(parents=True)
    command = AsyncMock()
    monkeypatch.setattr(actions, "_command", command)

    result = asyncio.run(
        AcrTaskBuildAction(
            "subscription-id", "orviondev.azurecr.io", "orvion/backend"
        ).execute(_action(directory), run_factory(), workspace)
    )

    assert not result.succeeded
    assert "Dockerfile" in result.stderr
    command.assert_not_awaited()


def test_acr_task_build_excludes_runner_virtualenv_from_windows_upload_context(
    tmp_path, run_factory, monkeypatch
) -> None:
    workspace = tmp_path / "run-id"
    workspace.mkdir()
    (workspace / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    generated = workspace / ".sdlc" / "venv" / "bin"
    generated.mkdir(parents=True)
    (generated / "python").write_text("unix-link-placeholder", encoding="utf-8")
    captured = []

    async def command(
        argv, *, outputs=(), on_output=None, timeout_seconds=None, cwd=None
    ):
        context = Path(argv[-1])
        captured.append(context)
        assert context.is_absolute()
        assert context != workspace
        assert (context / "Dockerfile").is_file()
        assert not (context / ".sdlc").exists()
        started = actions.datetime.now(actions.UTC)
        return actions.CommandExecutionResult(
            "", "", 0, started, started, outputs=outputs
        )

    monkeypatch.setattr(actions, "_command", command)
    result = asyncio.run(
        AcrTaskBuildAction(
            "subscription-id", "orviondev.azurecr.io", "orvion/backend"
        ).execute(_action("."), run_factory(), workspace)
    )

    assert result.succeeded
    assert len(captured) == 1


def test_acr_task_build_prefers_immutable_run_registry_snapshot(
    tmp_path, run_factory, monkeypatch
) -> None:
    workspace = tmp_path / "run-id"
    workspace.mkdir()
    (workspace / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    commands = []

    async def command(
        argv, *, outputs=(), on_output=None, timeout_seconds=None, cwd=None
    ):
        commands.append(argv)
        started = actions.datetime.now(actions.UTC)
        return actions.CommandExecutionResult(
            "", "", 0, started, started, outputs=outputs
        )

    monkeypatch.setattr(actions, "_command", command)
    snapshot = BuiltInActionReference(
        "container.build",
        "1",
        inputs=(
            ("directory", "."),
            ("subscription_id", "component-subscription"),
            ("login_server", "componentacr.azurecr.io"),
            ("image_repository", "services/orders"),
        ),
    )
    handler = AcrTaskBuildAction(
        "global-subscription", "globalacr.azurecr.io", "wrong/repository"
    )

    result = asyncio.run(handler.execute(snapshot, run_factory(), workspace))
    command_values = commands[0]

    assert result.succeeded
    assert command_values[command_values.index("--subscription") + 1] == (
        "component-subscription"
    )
    assert command_values[command_values.index("--registry") + 1] == "componentacr"
    assert command_values[command_values.index("--image") + 1].startswith(
        "services/orders:"
    )
    assert "globalacr" not in " ".join(command_values)


def test_acr_publish_captures_verified_sha256_digest(
    tmp_path, run_factory, monkeypatch
) -> None:
    digest = "sha256:" + "a" * 64

    async def command(argv, *, outputs=(), on_output=None, timeout_seconds=None):
        assert timeout_seconds == 60
        started = actions.datetime.now(actions.UTC)
        return actions.CommandExecutionResult(digest + "\n", "", 0, started, started)

    monkeypatch.setattr(actions, "_command", command)
    run = run_factory().with_outputs(
        (("image_reference", "orviondev.azurecr.io/orvion/backend:run"),)
    )
    result = asyncio.run(
        AcrRegistryPublishAction(
            "subscription-id", "orviondev.azurecr.io", "orvion/backend"
        ).execute(BuiltInActionReference("registry.publish", "1"), run, tmp_path)
    )

    assert result.succeeded
    assert dict(result.outputs)["image_digest"] == (
        "orviondev.azurecr.io/orvion/backend@" + digest
    )
