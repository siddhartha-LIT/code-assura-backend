from pathlib import Path

from app.core.config import settings
from app.core.exceptions import OperationNotReadyError
from app.domain.common.errors import DomainValidationError
from app.domain.common.identifiers import EntityId
from app.domain.pipelines.components import ComponentLanguage
from app.domain.pipelines.definitions import BuiltInActionReference
from app.domain.pipelines.paths import validate_dockerfile_directory
from app.domain.runs.models import PipelineRun
from app.services.component_service import PipelineComponentService
from app.services.pipeline_config_service import PipelineConfigService
from app.services.pipeline_run_service import PipelineRunService
from app.services.ports import CommitMetadata
from app.services.repository_service import RepositoryIntegrationService


class LocalPipelineRunService:
    """Prepares a durable run from a backend-owned workload template."""

    def __init__(
        self,
        repositories: RepositoryIntegrationService,
        components: PipelineComponentService,
        configs: PipelineConfigService,
        runs: PipelineRunService,
    ) -> None:
        self._repositories = repositories
        self._components = components
        self._configs = configs
        self._runs = runs

    def prepare(
        self,
        pipeline_id: EntityId,
        repository_id: EntityId,
        branch: str,
        *,
        mode: str = "validation_only",
        registry_binding: dict[str, str] | None = None,
    ) -> PipelineRun:
        repository = self._repositories.get_repository(repository_id)
        if repository.pipeline_id != pipeline_id:
            raise DomainValidationError("repository belongs to another pipeline")
        _, total = self._components.list(pipeline_id, 0, 100)
        if total == 0:
            raise OperationNotReadyError("pipeline has no component configuration")
        commit_sha = self._repositories.resolve_branch(repository_id, branch)
        commit = self._repositories.commit_metadata(repository_id, commit_sha)
        return self.prepare_at_commit(
            pipeline_id,
            repository_id,
            branch,
            commit_sha,
            trigger_type=(
                "MANUAL_VALIDATION"
                if mode == "validation_only"
                else "MANUAL_CICD"
                if mode == "full_cicd"
                else "MANUAL"
            ),
            triggered_by="authenticated platform user",
            commit=commit,
            registry_binding=registry_binding,
        )

    def prepare_at_commit(
        self,
        pipeline_id: EntityId,
        repository_id: EntityId,
        branch: str,
        commit_sha: str,
        *,
        trigger_type: str,
        triggered_by: str | None,
        commit: CommitMetadata | None = None,
        pull_request_number: int | None = None,
        registry_binding: dict[str, str] | None = None,
    ) -> PipelineRun:
        repository = self._repositories.get_repository(repository_id)
        if repository.pipeline_id != pipeline_id:
            raise DomainValidationError("repository belongs to another pipeline")
        components, total = self._components.list(pipeline_id, 0, 100)
        if total == 0:
            raise OperationNotReadyError("pipeline has no component configuration")
        component = components[-1]
        commit = commit or self._repositories.commit_metadata(repository_id, commit_sha)
        template_names = {
            ComponentLanguage.PYTHON: "python-pipeline.yaml",
            ComponentLanguage.REACT: "react-pipeline.yaml",
        }
        template_name = template_names.get(component.language)
        if template_name is None:
            raise OperationNotReadyError(
                "no backend-owned pipeline template supports language: "
                f"{component.language.value}"
            )
        template_path = (
            Path(__file__).resolve().parents[1] / "templates" / template_name
        )
        source = template_path.read_text(encoding="utf-8")
        dockerfile_directory = validate_dockerfile_directory(
            getattr(component, "dockerfile_directory", ".")
        )
        workspace_directory = (
            "/workspace"
            if dockerfile_directory == "."
            else f"/workspace/{dockerfile_directory}"
        )
        config = self._configs.publish_yaml(
            pipeline_id,
            source,
            {
                "language": component.language.value,
                "runtime_version": component.language_version,
                "framework": component.framework.value,
                "artifact_type": component.artifact_type.value,
                "component_id": str(getattr(component, "id", "")),
                "coverage_threshold": 0,
                "dockerfile_directory": dockerfile_directory,
                "docker_build_context": workspace_directory,
                "dockerfile_path": f"{workspace_directory}/Dockerfile",
                "scanner_exclude_csv": (
                    ".sdlc,.venv,venv,.git,node_modules,alembic,docs,scripts"
                ),
                "scanner_exclude_regex": (
                    r"(^|/)(\.sdlc|\.venv|venv|\.git|node_modules|"
                    r"alembic|docs|scripts)(/|$)"
                ),
                "trivy_severity": "UNKNOWN,LOW,MEDIUM,HIGH,CRITICAL",
                "iac_scanning_enabled": settings.pipeline_iac_scanning_enabled,
                "license_allow": settings.pipeline_license_allow,
                "license_deny": settings.pipeline_license_deny,
                "license_review": settings.pipeline_license_review,
                "approved_technologies": settings.pipeline_approved_technologies,
                "cosign_enabled": settings.pipeline_cosign_enabled,
                "cosign_certificate_oidc_issuer": (
                    settings.pipeline_cosign_certificate_oidc_issuer
                ),
                "cosign_certificate_identity": (
                    settings.pipeline_cosign_certificate_identity
                ),
                "registry_azure_connection_id": (
                    registry_binding or {}
                ).get("azure_connection_id", ""),
                "registry_subscription_id": (registry_binding or {}).get(
                    "subscription_id", ""
                ),
                "registry_resource_id": (registry_binding or {}).get(
                    "registry_resource_id", ""
                ),
                "registry_login_server": (registry_binding or {}).get(
                    "login_server", ""
                ),
                "registry_image_repository": (registry_binding or {}).get(
                    "image_repository", ""
                ),
            },
        )
        definition = self._configs.get_resolved_definition(config.id)
        supported_actions = {
            "source.checkout@1",
            "container.build@1",
            "registry.publish@1",
            "supply-chain.evidence@1",
            "azure.container-app.deploy@1",
        }
        unsupported_actions = sorted(
            {
                step.operation.reference
                for stage in definition.stages
                for step in stage.steps
                if isinstance(step.operation, BuiltInActionReference)
                and step.operation.reference not in supported_actions
            }
        )
        if unsupported_actions:
            raise DomainValidationError(
                "backend template contains unsupported platform action(s): "
                + ", ".join(unsupported_actions)
            )
        checkout_steps = [
            step
            for group in definition.groups
            for stage in group.stages
            for step in stage.steps
            if isinstance(step.operation, BuiltInActionReference)
            and step.operation.reference == "source.checkout@1"
        ]
        if len(checkout_steps) != 1:
            raise DomainValidationError(
                "backend template must contain exactly one source.checkout@1 action"
            )
        return self._runs.create(
            pipeline_id=pipeline_id,
            config_version_id=config.id,
            repository_id=repository_id,
            source_branch=branch,
            source_commit=commit_sha,
            trigger_type=trigger_type,
            triggered_by=triggered_by,
            commit_author=commit.author or None,
            commit_message=commit.message or None,
            commit_timestamp=commit.timestamp,
            pull_request_number=pull_request_number,
        )
