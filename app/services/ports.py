from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Protocol
from uuid import UUID

from app.domain.common.identifiers import EntityId
from app.domain.pipelines.components import (
    ComponentFramework,
    ComponentLanguage,
    ComponentType,
    MigrationTool,
    PipelineComponent,
)
from app.domain.pipelines.definitions import (
    ContainerCommand,
    ControlledCommand,
    ResolvedPipelineDefinition,
)
from app.domain.pipelines.models import Pipeline, PipelineConfigVersion
from app.domain.pipelines.triggers import PipelineTrigger
from app.domain.projects.models import Project, ProjectStatus
from app.domain.repositories.models import (
    GitProvider,
    Repository,
    RepositoryCredential,
)
from app.domain.runs.models import PendingStepLogEntry, PipelineRun, StepLogEntry

if TYPE_CHECKING:
    from app.services.execution.results import CommandExecutionResult


class ProjectRepositoryPort(Protocol):
    def add(self, project: Project) -> None: ...
    def get(self, project_id: EntityId) -> Project | None: ...
    def list(self, offset: int, limit: int) -> tuple[tuple[Project, ...], int]: ...
    def exists_name(self, name: str) -> bool: ...
    def get_for_organization(
        self, project_id: EntityId, organization_id: UUID
    ) -> Project | None: ...
    def list_for_organization(
        self, organization_id: UUID, offset: int, limit: int
    ) -> tuple[tuple[Project, ...], int]: ...
    def exists_name_for_organization(
        self, organization_id: UUID, name: str
    ) -> bool: ...
    def update_status(self, project_id: EntityId, status: ProjectStatus) -> None: ...


class PipelineRepositoryPort(Protocol):
    def add(self, pipeline: Pipeline) -> None: ...
    def replace(self, pipeline: Pipeline) -> None: ...
    def get(self, pipeline_id: EntityId) -> Pipeline | None: ...
    def list_by_project(
        self, project_id: EntityId, offset: int, limit: int
    ) -> tuple[tuple[Pipeline, ...], int]: ...
    def exists_name(self, project_id: EntityId, name: str) -> bool: ...
    def delete(self, pipeline_id: EntityId) -> None: ...


class PipelineComponentRepositoryPort(Protocol):
    def add(self, component: PipelineComponent) -> None: ...
    def save_current(self, component: PipelineComponent) -> PipelineComponent: ...
    def options(self) -> dict[str, object]: ...
    def default_language_version(self, language: ComponentLanguage) -> str | None: ...
    def supports_configuration(
        self,
        component: ComponentType,
        language: ComponentLanguage,
        framework: ComponentFramework,
        migration_tool: MigrationTool,
        language_version: str,
    ) -> bool: ...
    def list_by_pipeline(
        self, pipeline_id: EntityId, offset: int, limit: int
    ) -> tuple[tuple[PipelineComponent, ...], int]: ...


class PipelineTriggerRepositoryPort(Protocol):
    def add(self, trigger: PipelineTrigger) -> None: ...
    def list_by_pipeline(
        self, pipeline_id: UUID, offset: int, limit: int
    ) -> tuple[tuple[PipelineTrigger, ...], int]: ...
    def claim_delivery(self, pipeline_id: UUID, delivery_key: str) -> bool: ...


class RepositoryBranchValidatorPort(Protocol):
    def validate_branch(self, repository_id: UUID, branch: str) -> None: ...


class PipelineConfigRepositoryPort(Protocol):
    def add(self, config: PipelineConfigVersion) -> None: ...
    def get(self, config_id: EntityId) -> PipelineConfigVersion | None: ...
    def list_by_pipeline(
        self, pipeline_id: EntityId, offset: int, limit: int
    ) -> tuple[tuple[PipelineConfigVersion, ...], int]: ...
    def next_version(self, pipeline_id: EntityId) -> int: ...
    def exists_hash(self, pipeline_id: EntityId, content_hash: str) -> bool: ...
    def get_by_hash(
        self, pipeline_id: EntityId, content_hash: str
    ) -> PipelineConfigVersion | None: ...


class ResolvedDefinitionRepositoryPort(Protocol):
    def add(self, definition: ResolvedPipelineDefinition) -> None: ...
    def get_by_config_version(
        self, config_version_id: EntityId
    ) -> ResolvedPipelineDefinition | None: ...


class PipelineDefinitionResolverPort(Protocol):
    def resolve(self, config: PipelineConfigVersion) -> ResolvedPipelineDefinition: ...


class PipelineRunRepositoryPort(Protocol):
    def add(self, run: PipelineRun) -> None: ...
    def claim(self, run_id: EntityId) -> PipelineRun | None: ...
    def replace(self, run: PipelineRun) -> None: ...

    def normalize_release_eligible_status(self, run: PipelineRun) -> None: ...
    def append_step_log_entries(
        self,
        run_id: EntityId,
        stage_run_id: EntityId,
        step_run_id: EntityId,
        entries: tuple[PendingStepLogEntry, ...],
    ) -> tuple[StepLogEntry, ...]: ...
    def list_log_entries(
        self,
        run_id: EntityId,
        after_sequence: int,
        limit: int,
        step_run_id: EntityId | None = None,
        stage_run_id: EntityId | None = None,
    ) -> tuple[tuple[StepLogEntry, ...], bool]: ...
    def get(self, run_id: EntityId) -> PipelineRun | None: ...
    def list_by_pipeline(
        self, pipeline_id: EntityId, offset: int, limit: int
    ) -> tuple[tuple[PipelineRun, ...], int]: ...


class CommandExecutorPort(Protocol):
    async def execute(
        self,
        command: ControlledCommand | ContainerCommand,
        workspace: Path,
        on_output: Callable[[str, str], None] | None = None,
        execution_id: str | None = None,
    ) -> "CommandExecutionResult": ...


class RunWorkspacePort(Protocol):
    def prepare(self, run_id: EntityId) -> Path: ...
    def clone(self, source_run_id: EntityId, target_run_id: EntityId) -> bool: ...
    def cleanup(self, run_id: EntityId) -> None: ...


class DeploymentTargetLockPort(Protocol):
    def acquire(self, target: str) -> AbstractAsyncContextManager[None]: ...


# --- Git integration --------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ValidatedRepository:
    external_id: str
    full_name: str
    default_branch: str
    description: str


@dataclass(frozen=True, slots=True)
class CommitMetadata:
    author: str
    message: str
    timestamp: datetime | None


class CredentialStorePort(Protocol):
    def add(self, credential: RepositoryCredential) -> None: ...
    def get(self, credential_id: UUID) -> RepositoryCredential | None: ...
    def list_by_pipeline(
        self, pipeline_id: UUID, offset: int, limit: int
    ) -> tuple[tuple[RepositoryCredential, ...], int]: ...


class RepositoryStorePort(Protocol):
    # Raises ConflictError when the repository is already connected.
    def add(self, repository: Repository) -> None: ...
    def get(self, repository_id: UUID) -> Repository | None: ...
    def list_by_pipeline(
        self, pipeline_id: UUID, offset: int, limit: int
    ) -> tuple[tuple[Repository, ...], int]: ...


class GitProviderPort(Protocol):
    # Raises ValueError for bad input/credentials and
    # GitProviderUnavailableError when the provider cannot answer.
    def validate(
        self,
        provider: GitProvider,
        repository_url: str,
        username: str,
        pat_token: str,
    ) -> ValidatedRepository: ...
    def list_branches(
        self,
        repository: Repository,
        username: str,
        pat_token: str,
    ) -> tuple[str, ...]: ...
    def resolve_branch(
        self,
        repository: Repository,
        branch: str,
        username: str,
        pat_token: str,
    ) -> str: ...
    def read_file(
        self,
        repository: Repository,
        path: str,
        commit_sha: str,
        username: str,
        pat_token: str,
    ) -> str: ...
    def commit_metadata(
        self, repository: Repository, commit_sha: str, username: str, pat_token: str
    ) -> CommitMetadata: ...


class PipelineDirectoryPort(Protocol):
    """Read-only check that a pipeline exists (repositories hang off pipelines)."""

    def exists(self, pipeline_id: UUID) -> bool: ...
