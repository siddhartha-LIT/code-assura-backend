import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth.dependencies import get_authenticated_principal
from app.auth.models import ActorType, AuthenticatedPrincipal
from app.auth.permissions import Role
from app.core.config import settings
from app.core.container import ApplicationContainer
from app.core.exceptions import UnsupportedOperationError
from app.crud.crud_pipeline import (
    SqlPipelineConfigRepository,
    SqlPipelineRepository,
    SqlResolvedDefinitionRepository,
    _resolved_from_json,
    _resolved_to_json,
)
from app.crud.memory import InMemoryPipelineRunRepository
from app.crud.memory_execution import InMemoryExecutionQueueStore
from app.db.base import Base
from app.domain.common.errors import DomainValidationError
from app.domain.pipelines.components import (
    ArtifactType,
    ComponentFramework,
    ComponentLanguage,
)
from app.domain.pipelines.definitions import (
    BuiltInActionReference,
    ContainerCommand,
    GroupDefinition,
    ResolvedPipelineDefinition,
    StageDefinition,
)
from app.domain.pipelines.models import (
    Pipeline,
    PipelineConfigVersion,
    PipelineDefinitionMode,
)
from app.main import create_app
from app.models.pipeline import (
    PipelineConfigVersionModel,
    PipelineModel,
    ResolvedDefinitionModel,
)
from app.services.execution.actions import ActionRegistry, SecretRedactor
from app.services.execution.docker import DockerContainerExecutor
from app.services.execution.engine import PipelineExecutionEngine
from app.services.execution.workspace import LocalRunWorkspace
from app.services.execution_queue_service import ExecutionQueueService
from app.services.local_pipeline_service import LocalPipelineRunService
from app.services.pipeline_config_service import PipelineConfigService
from app.services.pipeline_run_service import PipelineRunService
from app.services.pipeline_yaml import PipelineYamlResolver
from app.services.ports import CommitMetadata
from app.services.resolvers import StandardTemplateResolver
from tests.task3.conftest import RecordingExecutor, command_step, make_run


def _config(source: str) -> PipelineConfigVersion:
    return PipelineConfigVersion(
        id=uuid4(),
        pipeline_id=uuid4(),
        version=1,
        definition_mode=PipelineDefinitionMode.ADVANCED_DEVOPS_YAML,
        canonical_definition=source,
        content_hash="a" * 64,
    )


def test_resolves_group_stage_step_and_typed_runtime_interpolation() -> None:
    source = """
version: 1
groups:
  - name: source
    display_name: Source
    stages:
      - name: checkout
        display_name: Checkout
        steps:
          - name: checkout_source
            display_name: Checkout Source
            uses: source.checkout@1
  - name: validate
    display_name: Validate
    depends_on: [source]
    stages:
      - name: runtime
        display_name: Runtime
        steps:
          - name: python_version
            display_name: Python Version
            image: python:${config.runtime_version}-slim
            run: [python, --version]
"""
    definition = PipelineYamlResolver({"runtime_version": "3.12"}).resolve(
        _config(source)
    )

    assert [group.group_id for group in definition.groups] == ["source", "validate"]
    assert definition.groups[1].depends_on == ("source",)
    checkout = definition.groups[0].stages[0].steps[0].operation
    command = definition.groups[1].stages[0].steps[0].operation
    assert isinstance(checkout, BuiltInActionReference)
    assert checkout.reference == "source.checkout@1"
    assert isinstance(command, ContainerCommand)
    assert command.image == "python:3.12-slim"
    assert command.argv == ("python", "--version")
    assert definition.groups[0].stages[0].steps[0].continue_on_error is False


@pytest.mark.parametrize("value", ["true", "false"])
def test_rejects_string_continue_on_error(value: str) -> None:
    source = f"""
version: 1
groups:
  - name: test
    display_name: TEST
    stages:
      - name: quality
        display_name: Quality
        steps:
          - name: lint
            display_name: Lint
            image: python:3.12-slim
            run: [ruff, check, .]
            continue_on_error: "{value}"
"""

    with pytest.raises(DomainValidationError, match="must be a boolean"):
        PipelineYamlResolver({}).resolve(_config(source))


def test_resolved_definition_round_trip_retains_continue_on_error() -> None:
    source = """
version: 1
groups:
  - name: test
    display_name: TEST
    stages:
      - name: quality
        display_name: Quality
        steps:
          - name: lint
            display_name: Lint
            image: python:3.12-slim
            run: [ruff, check, .]
            continue_on_error: true
"""
    definition = PipelineYamlResolver({}).resolve(_config(source))

    restored = _resolved_from_json(
        str(definition.id),
        str(definition.config_version_id),
        _resolved_to_json(definition),
    )

    assert restored.stages[0].steps[0].continue_on_error is True


@pytest.mark.parametrize(
    "step",
    [
        "image: python:3.12-slim\n            run: python --version",
        "image: python:3.12-slim\n"
        "            uses: source.checkout@1\n"
        "            run: [python, --version]",
        "image: python:${secret.pat}\n            run: [python, --version]",
        "image: alpine:3.22\n            run: [sh, -c, echo unsafe]",
    ],
)
def test_rejects_unsafe_or_ambiguous_step_contract(step: str) -> None:
    source = f"""
version: 1
groups:
  - name: validate
    stages:
      - name: runtime
        steps:
          - name: python_version
            {step}
"""
    with pytest.raises(DomainValidationError):
        PipelineYamlResolver({"runtime_version": "3.12"}).resolve(_config(source))


def test_rejects_group_dependency_cycle() -> None:
    source = """
version: 1
groups:
  - name: one
    display_name: One
    depends_on: [two]
    stages:
      - name: first
        display_name: First
        steps:
          - name: first_step
            display_name: First Step
            image: busybox:1.37
            run: ["true"]
  - name: two
    display_name: Two
    depends_on: [one]
    stages:
      - name: second
        display_name: Second
        steps:
          - name: second_step
            display_name: Second Step
            image: busybox:1.37
            run: ["true"]
"""
    with pytest.raises(DomainValidationError, match="cycle"):
        PipelineYamlResolver({}).resolve(_config(source))


def test_action_registry_lookup_and_secret_redaction() -> None:
    registry = ActionRegistry()
    handler = object()
    registry.register("source.checkout@1", handler)  # type: ignore[arg-type]

    assert registry.lookup("source.checkout@1") is handler
    with pytest.raises(UnsupportedOperationError):
        registry.lookup("missing@1")
    assert (
        SecretRedactor("github_pat_secret").redact("failed github_pat_secret")
        == "failed ***"
    )


def test_group_dag_controls_stage_execution_order(tmp_path) -> None:
    source_stage = StageDefinition(
        "checkout",
        "Checkout",
        0,
        (command_step("checkout"),),
        group_id="source",
    )
    validate_stage = StageDefinition(
        "runtime",
        "Runtime",
        1,
        (command_step("runtime"),),
        group_id="validate",
    )
    base_run = make_run((source_stage, validate_stage))
    definition = ResolvedPipelineDefinition(
        id=base_run.resolved_definition.id,
        config_version_id=base_run.config_version.id,
        content_hash=base_run.resolved_definition.content_hash,
        stages=(source_stage, validate_stage),
        groups=(
            GroupDefinition("validate", "Validate", 0, (validate_stage,), ("source",)),
            GroupDefinition("source", "Source", 1, (source_stage,)),
        ),
    )
    run = replace(base_run, resolved_definition=definition)
    executor = RecordingExecutor()

    result = asyncio.run(
        PipelineExecutionEngine(executor, LocalRunWorkspace(tmp_path)).execute(run)
    )

    assert executor.calls == ["checkout", "runtime"]
    assert result.status.value == "PASSED"


def test_docker_executor_mounts_only_the_run_workspace(tmp_path) -> None:
    workspace = tmp_path / "run-id"
    workspace.mkdir()

    mount, error = asyncio.run(DockerContainerExecutor()._mount(workspace))

    assert error is None
    assert mount == f"type=bind,src={workspace.resolve()},dst=/workspace"


def test_backend_python_template_has_final_groups_and_release_order() -> None:
    source = (
        Path(__file__).resolve().parents[2]
        / "app"
        / "templates"
        / "python-pipeline.yaml"
    ).read_text(encoding="utf-8")
    definition = PipelineYamlResolver(
        {
            "language": "python",
            "runtime_version": "3.11",
            "framework": "FastAPI",
            "artifact_type": "oci_container",
            "coverage_threshold": 0,
            "dockerfile_directory": ".",
            "docker_build_context": "/workspace",
            "dockerfile_path": "/workspace/Dockerfile",
        }
    ).resolve(_config(source))

    assert [group.name for group in definition.groups] == [
        "SOURCE",
        "VALIDATE",
        "BUILD",
        "TEST",
        "SECURITY",
        "PACKAGE",
        "DEV",
        "DEV GATE",
    ]
    package = next(group for group in definition.groups if group.group_id == "package")
    dev = next(group for group in definition.groups if group.group_id == "dev")
    assert [stage.stage_id for stage in package.stages] == [
        "build_docker_image",
        "trivy_image_vulnerability_scan",
        "generate_image_metadata",
        "push_image_acr",
        "capture_immutable_image_digest",
        "bind_sbom_evidence",
        "license_compliance",
        "provenance_attestation",
        "artifact_signing",
    ]
    build = package.stages[0].steps[0].operation
    scan = package.stages[1].steps[0].operation
    publish = package.stages[3].steps[0].operation
    digest = package.stages[4].steps[0].operation
    dev_gate = next(
        group for group in definition.groups if group.group_id == "dev_gate"
    )
    assert dev_gate.depends_on == ("dev",)
    deploy = dev.stages[4].steps[0].operation
    assert isinstance(build, BuiltInActionReference)
    assert build.reference == "container.build@1"
    assert {
        key: build.input_values()[key] for key in ("context", "directory", "dockerfile")
    } == {
        "context": "/workspace",
        "directory": ".",
        "dockerfile": "/workspace/Dockerfile",
    }
    assert isinstance(scan, ContainerCommand)
    assert scan.mount_docker_socket is True
    assert "${outputs.image_reference}" in scan.argv
    assert isinstance(publish, BuiltInActionReference)
    assert publish.reference == "registry.publish@1"
    assert isinstance(digest, BuiltInActionReference)
    assert digest.reference == "registry.publish@1"
    assert digest.input_values()["operation"] == "digest"
    assert isinstance(deploy, BuiltInActionReference)
    assert deploy.reference == "azure.container-app.deploy@1"
    assert deploy.input_values() == {"operation": "deploy"}
    non_blocking = {
        step.step_id
        for group in definition.groups
        for stage in group.stages
        for step in stage.steps
        if step.continue_on_error
    }
    assert non_blocking == {
        "ruff_check",
        "ruff_report",
        "ruff_format_check",
        "mypy",
        "pytest_coverage",
        "gitleaks",
        "semgrep",
        "bandit",
        "pip_audit",
        "trivy_repository",
        "trivy_built_image",
        "architecture_compliance",
        "trivy_iac",
        "bind_sbom",
        "license_compliance",
        "provenance_attestation",
        "cosign_sign_verify",
    }
    steps = {
        step.step_id: step
        for group in definition.groups
        for stage in group.stages
        for step in stage.steps
    }
    strict_steps = {
        "checkout_source",
        "validate_python_workload",
        "validate_python_runtime",
        "validate_application_dockerfile",
        "create_shared_virtual_environment",
        "install_requirements",
        "install_pyproject",
        "install_setup",
        "install_quality_toolchain",
        "build_application_image",
        "record_image_metadata",
    }
    assert strict_steps <= steps.keys()
    assert all(not steps[step_id].continue_on_error for step_id in strict_steps)
    semgrep = steps["semgrep"]
    assert isinstance(semgrep.operation, ContainerCommand)
    assert "--error" not in semgrep.operation.argv
    assert semgrep.continue_on_error is True

    restored = _resolved_from_json(
        str(definition.id),
        str(definition.config_version_id),
        _resolved_to_json(definition),
    )
    restored_steps = {
        step.step_id: step for stage in restored.stages for step in stage.steps
    }
    assert {
        step_id: restored_steps[step_id].continue_on_error for step_id in steps
    } == {step_id: step.continue_on_error for step_id, step in steps.items()}


def test_frontend_react_template_has_expected_stages_and_shared_delivery() -> None:
    source = (
        Path(__file__).resolve().parents[2]
        / "app"
        / "templates"
        / "react-pipeline.yaml"
    ).read_text(encoding="utf-8")
    definition = PipelineYamlResolver(
        {
            "language": "react",
            "runtime_version": "22",
            "framework": "Vite",
            "artifact_type": "oci_container",
            "coverage_threshold": 0,
            "dockerfile_directory": ".",
            "docker_build_context": "/workspace",
            "dockerfile_path": "/workspace/Dockerfile",
            "trivy_severity": "UNKNOWN,LOW,MEDIUM,HIGH,CRITICAL",
        }
    ).resolve(_config(source))

    assert [group.group_id for group in definition.groups] == [
        "source",
        "validate",
        "build",
        "test",
        "security",
        "package",
        "dev",
        "dev_gate",
    ]
    groups = {group.group_id: group for group in definition.groups}
    assert [stage.stage_id for stage in groups["build"].stages] == [
        "runtime_setup",
        "dependency_installation",
        "production_build",
    ]
    assert [stage.stage_id for stage in groups["test"].stages] == [
        "eslint",
        "typescript_type_check",
        "unit_tests_coverage",
    ]
    assert [stage.stage_id for stage in groups["security"].stages] == [
        "gitleaks_secret_scan",
        "semgrep_sast",
        "npm_audit_dependency_scan",
        "trivy_repository_scan",
        "iac_security_scan",
    ]
    steps = {
        step.step_id: step
        for group in definition.groups
        for stage in group.stages
        for step in stage.steps
    }
    assert steps["npm_clean_install"].operation.argv == (
        "npm",
        "ci",
        "--no-audit",
        "--no-fund",
    )
    assert steps["build_react_application"].operation.argv == (
        "npm",
        "run",
        "build",
    )
    assert steps["eslint_check"].continue_on_error is True
    assert steps["typescript_check"].continue_on_error is True
    assert steps["npm_test_coverage"].continue_on_error is True
    assert (
        "ORVION_COVERAGE_THRESHOLD",
        "0",
    ) in steps["npm_test_coverage"].operation.environment
    assert isinstance(
        steps["build_application_image"].operation, BuiltInActionReference
    )
    assert steps["build_application_image"].operation.reference == "container.build@1"
    assert isinstance(steps["deploy_immutable_image"].operation, BuiltInActionReference)
    assert (
        steps["deploy_immutable_image"].operation.reference
        == "azure.container-app.deploy@1"
    )


@pytest.mark.parametrize(
    ("files", "selected_detection", "selected_install"),
    [
        (
            ("requirements.txt",),
            "requirements_detected",
            "install_requirements",
        ),
        (("pyproject.toml",), "pyproject_detected", "install_pyproject"),
        (("setup.py",), "setup_detected", "install_setup"),
        ((), "simple_python_repository", None),
        (
            ("requirements.txt", "pyproject.toml", "setup.py"),
            "requirements_detected",
            "install_requirements",
        ),
    ],
)
def test_dependency_manifest_conditions_select_one_strategy(
    tmp_path, files, selected_detection, selected_install
) -> None:
    source = (
        Path(__file__).resolve().parents[2]
        / "app"
        / "templates"
        / "python-pipeline.yaml"
    ).read_text(encoding="utf-8")
    definition = PipelineYamlResolver(
        {
            "language": "python",
            "runtime_version": "3.12",
            "framework": "FastAPI",
            "artifact_type": "oci_container",
            "coverage_threshold": 0,
            "dockerfile_directory": ".",
            "docker_build_context": "/workspace",
            "dockerfile_path": "/workspace/Dockerfile",
        }
    ).resolve(_config(source))
    steps = {
        step.step_id: step
        for group in definition.groups
        for stage in group.stages
        for step in stage.steps
    }
    for filename in files:
        (tmp_path / filename).write_text("fixture", encoding="utf-8")

    detection_ids = {
        "requirements_detected",
        "pyproject_detected",
        "setup_detected",
        "simple_python_repository",
    }
    install_ids = {"install_requirements", "install_pyproject", "install_setup"}
    selected_detections = {
        step_id
        for step_id in detection_ids
        if PipelineExecutionEngine._condition_matches(steps[step_id], tmp_path)
    }
    selected_installs = {
        step_id
        for step_id in install_ids
        if PipelineExecutionEngine._condition_matches(steps[step_id], tmp_path)
    }

    assert selected_detections == {selected_detection}
    assert selected_installs == ({selected_install} if selected_install else set())


def test_backend_python_template_trivy_commands_use_single_severity_argument() -> None:
    source = (
        Path(__file__).resolve().parents[2]
        / "app"
        / "templates"
        / "python-pipeline.yaml"
    ).read_text(encoding="utf-8")
    definition = PipelineYamlResolver(
        {
            "language": "python",
            "runtime_version": "3.11",
            "framework": "FastAPI",
            "artifact_type": "oci_container",
            "coverage_threshold": 0,
            "dockerfile_directory": ".",
            "docker_build_context": "/workspace",
            "dockerfile_path": "/workspace/Dockerfile",
        }
    ).resolve(_config(source))
    steps = {step.step_id: step for stage in definition.stages for step in stage.steps}

    repository = steps["trivy_repository"]
    assert isinstance(repository.operation, ContainerCommand)
    assert repository.operation.argv[0] == "fs"
    assert repository.operation.argv[-1] == "/workspace"
    assert repository.operation.argv.count("/workspace") == 1
    assert (
        repository.operation.argv[repository.operation.argv.index("--severity") + 1]
        == "UNKNOWN,LOW,MEDIUM,HIGH,CRITICAL"
    )
    assert (
        repository.operation.argv[repository.operation.argv.index("--exit-code") + 1]
        == "0"
    )
    assert (
        repository.operation.argv[repository.operation.argv.index("--scanners") + 1]
        == "vuln"
    )
    assert (
        repository.operation.argv[
            repository.operation.argv.index("--detection-priority") + 1
        ]
        == "comprehensive"
    )
    assert repository.operation.argv[
        repository.operation.argv.index("--file-patterns") + 1
    ].startswith("pip:requirements")
    assert "--list-all-pkgs" in repository.operation.argv
    assert (
        repository.operation.argv[repository.operation.argv.index("--output") + 1]
        == "/workspace/.sdlc/trivy-repository.json"
    )
    assert repository.operation.shared_cache is None
    assert (
        repository.operation.argv[repository.operation.argv.index("--cache-dir") + 1]
        == "/workspace/.sdlc/cache/trivy"
    )
    assert repository.operation.argv.count("/workspace") == 1
    assert repository.continue_on_error is True

    image = steps["trivy_built_image"]
    assert isinstance(image.operation, ContainerCommand)
    assert image.operation.argv[0] == "image"
    assert image.operation.argv[-1] == "${outputs.image_reference}"
    assert image.operation.argv.count("${outputs.image_reference}") == 1
    assert image.operation.argv[image.operation.argv.index("--severity") + 1] == (
        "UNKNOWN,LOW,MEDIUM,HIGH,CRITICAL"
    )
    assert image.operation.argv[image.operation.argv.index("--exit-code") + 1] == "0"
    assert image.operation.argv[image.operation.argv.index("--scanners") + 1] == (
        "vuln"
    )
    assert (
        image.operation.argv[image.operation.argv.index("--detection-priority") + 1]
        == "comprehensive"
    )
    assert "--list-all-pkgs" in image.operation.argv
    assert image.operation.argv[image.operation.argv.index("--output") + 1] == (
        "/workspace/.sdlc/trivy-image.json"
    )
    assert image.operation.shared_cache is None
    assert image.operation.argv[image.operation.argv.index("--cache-dir") + 1] == (
        "/workspace/.sdlc/cache/trivy"
    )
    assert image.operation.argv.count("${outputs.image_reference}") == 1
    assert image.continue_on_error is True


def test_backend_python_template_bandit_excludes_runtime_directories() -> None:
    source = (
        Path(__file__).resolve().parents[2]
        / "app"
        / "templates"
        / "python-pipeline.yaml"
    ).read_text(encoding="utf-8")
    definition = PipelineYamlResolver(
        {
            "language": "python",
            "runtime_version": "3.11",
            "framework": "FastAPI",
            "artifact_type": "oci_container",
            "coverage_threshold": 0,
            "dockerfile_directory": ".",
            "docker_build_context": "/workspace",
            "dockerfile_path": "/workspace/Dockerfile",
        }
    ).resolve(_config(source))
    bandit = next(
        step
        for stage in definition.stages
        for step in stage.steps
        if step.step_id == "bandit"
    )

    assert isinstance(bandit.operation, ContainerCommand)
    assert bandit.operation.argv == (
        "/workspace/.sdlc/venv/bin/bandit",
        "-r",
        ".",
        "-x",
        "./.sdlc,./.venv,./venv,./.git,./node_modules",
        "-f",
        "json",
        "-o",
        "/workspace/.sdlc/bandit.json",
        "--exit-zero",
    )
    exclusions = bandit.operation.argv[4].split(",")
    assert exclusions == ["./.sdlc", "./.venv", "./venv", "./.git", "./node_modules"]
    assert "tests" not in exclusions
    assert "B101" not in bandit.operation.argv
    assert bandit.continue_on_error is True


def test_nested_dockerfile_directory_resolves_validation_and_build() -> None:
    source = (
        Path(__file__).resolve().parents[2]
        / "app"
        / "templates"
        / "python-pipeline.yaml"
    ).read_text(encoding="utf-8")
    definition = PipelineYamlResolver(
        {
            "language": "python",
            "runtime_version": "3.11",
            "framework": "FastAPI",
            "artifact_type": "oci_container",
            "coverage_threshold": 0,
            "dockerfile_directory": "services/orders",
            "docker_build_context": "/workspace/services/orders",
            "dockerfile_path": "/workspace/services/orders/Dockerfile",
        }
    ).resolve(_config(source))
    steps = {step.step_id: step for stage in definition.stages for step in stage.steps}

    validation = steps["validate_application_dockerfile"].operation
    assert isinstance(validation, ContainerCommand)
    assert validation.argv == (
        "test",
        "-f",
        "/workspace/services/orders/Dockerfile",
    )
    requirements = steps["requirements_detected"].operation
    assert isinstance(requirements, ContainerCommand)
    assert requirements.working_directory == "services/orders"
    pytest_command = steps["pytest_coverage"].operation
    assert isinstance(pytest_command, ContainerCommand)
    assert pytest_command.working_directory == "services/orders"
    assert "--junitxml=/workspace/.sdlc/junit.xml" in pytest_command.argv
    assert ("ORVION_COVERAGE_THRESHOLD", "0") in pytest_command.environment
    build = steps["build_application_image"].operation
    assert isinstance(build, BuiltInActionReference)
    assert {
        key: build.input_values()[key] for key in ("context", "directory", "dockerfile")
    } == {
        "context": "/workspace/services/orders",
        "directory": "services/orders",
        "dockerfile": "/workspace/services/orders/Dockerfile",
    }


def test_backend_template_checkout_is_generic_and_unique() -> None:
    source = (
        Path(__file__).resolve().parents[2]
        / "app"
        / "templates"
        / "python-pipeline.yaml"
    ).read_text(encoding="utf-8")
    assert source.count("uses: source.checkout@1") == 1
    checkout_block = source.split("uses: source.checkout@1", 1)[0].rsplit("- name:", 1)[
        -1
    ]
    assert "python" not in checkout_block.casefold()
    assert "project" not in checkout_block.casefold()
    assert "bi_backend" not in checkout_block.casefold()


def test_local_run_uses_backend_template_without_reading_application_yaml() -> None:
    pipeline_id, repository_id = uuid4(), uuid4()
    repositories = Mock()
    repositories.get_repository.return_value = SimpleNamespace(pipeline_id=pipeline_id)
    repositories.resolve_branch.return_value = "a" * 40
    repositories.commit_metadata.return_value = CommitMetadata("Ada", "change", None)
    component = SimpleNamespace(
        language=ComponentLanguage.PYTHON,
        language_version="3.11",
        framework=ComponentFramework.FASTAPI,
        artifact_type=ArtifactType.OCI_CONTAINER,
    )
    components = Mock()
    components.list.return_value = ((component,), 1)
    source = (
        Path(__file__).resolve().parents[2]
        / "app"
        / "templates"
        / "python-pipeline.yaml"
    ).read_text(encoding="utf-8")
    config = _config(source)
    definition = PipelineYamlResolver(
        {
            "language": "python",
            "runtime_version": "3.11",
            "framework": "FastAPI",
            "artifact_type": "oci_container",
            "coverage_threshold": 0,
            "dockerfile_directory": ".",
            "docker_build_context": "/workspace",
            "dockerfile_path": "/workspace/Dockerfile",
        }
    ).resolve(config)
    configs = Mock()
    configs.publish_yaml.return_value = config
    configs.get_resolved_definition.return_value = definition
    runs = Mock()
    runs.create.return_value = "created"

    result = LocalPipelineRunService(repositories, components, configs, runs).prepare(
        pipeline_id, repository_id, "main"
    )

    assert result == "created"
    assert not repositories.read_file.called
    call = runs.create.call_args.kwargs
    assert call["repository_id"] == repository_id
    assert call["source_commit"] == "a" * 40
    assert call["commit_author"] == "Ada"


def test_local_run_selects_react_template_for_frontend_component() -> None:
    pipeline_id, repository_id = uuid4(), uuid4()
    repositories = Mock()
    repositories.get_repository.return_value = SimpleNamespace(pipeline_id=pipeline_id)
    repositories.resolve_branch.return_value = "b" * 40
    repositories.commit_metadata.return_value = CommitMetadata("Grace", "ui", None)
    component = SimpleNamespace(
        language=ComponentLanguage.REACT,
        language_version="22",
        framework=ComponentFramework.VITE,
        artifact_type=ArtifactType.OCI_CONTAINER,
        dockerfile_directory="frontend",
    )
    components = Mock()
    components.list.return_value = ((component,), 1)
    source = (
        Path(__file__).resolve().parents[2]
        / "app"
        / "templates"
        / "react-pipeline.yaml"
    ).read_text(encoding="utf-8")
    config = _config(source)
    definition = PipelineYamlResolver(
        {
            "language": "react",
            "runtime_version": "22",
            "framework": "Vite",
            "artifact_type": "oci_container",
            "coverage_threshold": 0,
            "dockerfile_directory": "frontend",
            "docker_build_context": "/workspace/frontend",
            "dockerfile_path": "/workspace/frontend/Dockerfile",
            "scanner_exclude_csv": ".sdlc,node_modules",
            "scanner_exclude_regex": r"(^|/)(\.sdlc|node_modules)(/|$)",
            "trivy_severity": "UNKNOWN,LOW,MEDIUM,HIGH,CRITICAL",
        }
    ).resolve(config)
    configs = Mock()
    configs.publish_yaml.return_value = config
    configs.get_resolved_definition.return_value = definition
    runs = Mock()
    runs.create.return_value = "created"

    result = LocalPipelineRunService(repositories, components, configs, runs).prepare(
        pipeline_id, repository_id, "main"
    )

    assert result == "created"
    published_source = configs.publish_yaml.call_args.args[1]
    published_values = configs.publish_yaml.call_args.args[2]
    assert "Validate React Workload" in published_source
    assert "Validate Python Workload" not in published_source
    assert published_values["runtime_version"] == "22"
    assert published_values["docker_build_context"] == "/workspace/frontend"


def test_db_backed_local_run_ignores_stale_resolved_definition_context(
    monkeypatch,
) -> None:
    monkeypatch.setattr(settings, "auth_enabled", False)
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        execution_options={"schema_translate_map": {"oltp": None}},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(
        engine,
        tables=[
            PipelineConfigVersionModel.__table__,
            PipelineModel.__table__,
            ResolvedDefinitionModel.__table__,
        ],
    )
    session = sessionmaker(bind=engine)()
    pipelines = SqlPipelineRepository(session)
    configs = SqlPipelineConfigRepository(session)
    definitions = SqlResolvedDefinitionRepository(session)
    service = PipelineConfigService(
        configs, definitions, pipelines, StandardTemplateResolver()
    )
    pipeline = Pipeline(project_id=uuid4(), name="Local")
    pipelines.add(pipeline)
    source = (
        Path(__file__).resolve().parents[2]
        / "app"
        / "templates"
        / "python-pipeline.yaml"
    ).read_text(encoding="utf-8")
    canonical = source.replace("\r\n", "\n").strip() + "\n"
    values_311 = {
        "language": "python",
        "runtime_version": "3.11",
        "framework": "FastAPI",
        "artifact_type": "oci_container",
        "coverage_threshold": 0,
        "dockerfile_directory": ".",
        "docker_build_context": "/workspace",
        "dockerfile_path": "/workspace/Dockerfile",
    }
    legacy_context = json.dumps(
        values_311, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    legacy_hash = sha256(f"{canonical}\x00{legacy_context}".encode()).hexdigest()
    stale = PipelineConfigVersion(
        pipeline_id=pipeline.id,
        version=1,
        definition_mode=PipelineDefinitionMode.ADVANCED_DEVOPS_YAML,
        canonical_definition=canonical,
        content_hash=legacy_hash,
    )
    configs.add(stale)
    session.add(
        ResolvedDefinitionModel(
            id=str(uuid4()),
            config_version_id=str(stale.id),
            created_at=datetime.now(UTC),
            resolved_yaml=json.dumps(
                {
                    "schema_version": "1",
                    "content_hash": legacy_hash,
                    "stages": [
                        {
                            "stage_id": "legacy",
                            "name": "Legacy",
                            "order": 0,
                            "depends_on": [],
                            "group_id": "legacy",
                            "steps": [
                                {
                                    "step_id": "unsafe",
                                    "name": "Unsafe",
                                    "order": 0,
                                    "depends_on": [],
                                    "operation": {
                                        "type": "container",
                                        "image": "python:3.11-slim",
                                        "argv": ["python", "-c", "print('old')"],
                                    },
                                }
                            ],
                        }
                    ],
                    "groups": [
                        {
                            "group_id": "legacy",
                            "name": "Legacy",
                            "order": 0,
                            "depends_on": [],
                            "stage_ids": ["legacy"],
                        }
                    ],
                }
            ),
        )
    )
    session.commit()

    with pytest.raises(
        DomainValidationError, match="container command must not evaluate source text"
    ):
        service.get_resolved_definition(stale.id)

    repositories = Mock()
    repository_id = uuid4()
    repositories.get_repository.return_value = SimpleNamespace(pipeline_id=pipeline.id)
    repositories.resolve_branch.return_value = "a" * 40
    repositories.commit_metadata.return_value = CommitMetadata("Ada", "change", None)
    components = Mock()
    components.list.return_value = (
        (
            SimpleNamespace(
                language=ComponentLanguage.PYTHON,
                language_version="3.11",
                framework=ComponentFramework.FASTAPI,
                artifact_type=ArtifactType.OCI_CONTAINER,
            ),
        ),
        1,
    )
    run_store = InMemoryPipelineRunRepository()
    local_runs = LocalPipelineRunService(
        repositories,
        components,
        service,
        PipelineRunService(run_store, pipelines, configs, definitions),
    )
    execute_claimed = AsyncMock()
    execution = SimpleNamespace(
        claim=run_store.claim,
        execute_claimed=execute_claimed,
    )
    container = ApplicationContainer(
        local_pipeline_runs=local_runs,
        pipeline_execution=execution,
        execution_queue=ExecutionQueueService(InMemoryExecutionQueueStore()),
        runner_readiness=SimpleNamespace(require_ready=lambda _organization_id: None),
    )

    from app.auth.dependencies import get_authorized_pipeline_execute

    app = create_app(container)
    app.dependency_overrides[get_authorized_pipeline_execute] = lambda: pipeline
    organization_id = uuid4()
    app.dependency_overrides[get_authenticated_principal] = lambda: (
        AuthenticatedPrincipal(
            subject="pipeline-yaml-test",
            issuer="https://tests.orvion.invalid",
            actor_type=ActorType.USER,
            user_id=uuid4(),
            organization_id=organization_id,
            roles=frozenset({Role.DEVOPS_ENGINEER.value}),
        )
    )
    with TestClient(app) as client:
        response = client.post(
            f"/api/v1/pipelines/{pipeline.id}/local-runs",
            json={"repository_id": str(repository_id), "branch": "main"},
        )

    assert response.status_code == 201, response.text
    assert response.json()["run_mode"] == "validation_only"
    run = run_store.get(UUID(response.json()["id"]))
    assert run is not None
    assert run.trigger_type == "MANUAL_VALIDATION"
    execute_claimed.assert_not_awaited()
    queued = container.execution_queue.get_for_run(organization_id, run.id)
    assert queued.run_id == run.id
    assert run.config_version.version == 2
    assert run.config_version.id != stale.id
    assert run.config_version.content_hash != legacy_hash
    assert not repositories.read_file.called
    assert any(
        isinstance(step.operation, ContainerCommand)
        and step.operation.image == "python:3.11-slim"
        for stage in run.resolved_definition.stages
        for step in stage.steps
    )

    values_312 = {**values_311, "runtime_version": "3.12"}
    config_312 = service.publish_yaml(pipeline.id, source, values_312)
    definition_312 = service.get_resolved_definition(config_312.id)
    assert config_312.version == 3
    assert config_312.content_hash != run.config_version.content_hash
    assert any(
        isinstance(step.operation, ContainerCommand)
        and step.operation.image == "python:3.12-slim"
        for stage in definition_312.stages
        for step in stage.steps
    )

    session.close()
    engine.dispose()
