import asyncio
from pathlib import PurePosixPath
from unittest.mock import AsyncMock

import pytest

from app.domain.pipelines.definitions import BuiltInActionReference
from app.services.execution import actions
from app.services.execution.actions import ContainerBuildAction
from app.services.execution.docker import DockerContainerExecutor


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
