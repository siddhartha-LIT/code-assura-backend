from dataclasses import replace
from threading import RLock
from typing import TypeVar
from uuid import UUID

from app.core.exceptions import ConflictError, EntityNotFoundError
from app.domain.common.identifiers import EntityId
from app.domain.pipelines.components import (
    SUPPORTED_FRAMEWORKS,
    SUPPORTED_LANGUAGE_VERSIONS,
    SUPPORTED_LANGUAGES,
    SUPPORTED_MIGRATION_TOOLS,
    ArtifactType,
    ComponentFramework,
    ComponentLanguage,
    ComponentType,
    DatabaseType,
    MigrationTool,
    PipelineComponent,
)
from app.domain.pipelines.definitions import ResolvedPipelineDefinition
from app.domain.pipelines.models import Pipeline, PipelineConfigVersion
from app.domain.pipelines.triggers import PipelineTrigger
from app.domain.projects.models import Project, ProjectStatus
from app.domain.repositories.models import Repository, RepositoryCredential
from app.domain.runs.models import PendingStepLogEntry, PipelineRun, StepLogEntry
from app.domain.runs.state_machine import transition
from app.domain.runs.status import ExecutionStatus

T = TypeVar("T")


def _page(items: list[T], offset: int, limit: int) -> tuple[tuple[T, ...], int]:
    return tuple(items[offset : offset + limit]), len(items)


class InMemoryProjectRepository:
    def __init__(self) -> None:
        self._items: dict[EntityId, Project] = {}
        self._lock = RLock()

    def add(self, project: Project) -> None:
        with self._lock:
            self._items[project.id] = project

    def get(self, project_id: EntityId) -> Project | None:
        with self._lock:
            return self._items.get(project_id)

    def list(self, offset: int, limit: int) -> tuple[tuple[Project, ...], int]:
        with self._lock:
            return _page(list(self._items.values()), offset, limit)

    def exists_name(self, name: str) -> bool:
        normalized = name.strip().casefold()
        with self._lock:
            return any(
                item.name.strip().casefold() == normalized
                for item in self._items.values()
            )

    def get_for_organization(
        self, project_id: EntityId, organization_id: UUID
    ) -> Project | None:
        with self._lock:
            project = self._items.get(project_id)
            if project is None or project.organization_id != organization_id:
                return None
            return project

    def list_for_organization(
        self, organization_id: UUID, offset: int, limit: int
    ) -> tuple[tuple[Project, ...], int]:
        with self._lock:
            items = [
                item
                for item in self._items.values()
                if item.organization_id == organization_id
            ]
            return _page(items, offset, limit)

    def exists_name_for_organization(
        self, organization_id: UUID, name: str
    ) -> bool:
        normalized = name.strip().casefold()
        with self._lock:
            return any(
                item.organization_id == organization_id
                and item.name.strip().casefold() == normalized
                for item in self._items.values()
            )

    def update_status(self, project_id: EntityId, status: ProjectStatus) -> None:
        with self._lock:
            project = self._items.get(project_id)
            if project:
                self._items[project_id] = replace(project, status=status)


class InMemoryPipelineRepository:
    def __init__(self) -> None:
        self._items: dict[EntityId, Pipeline] = {}
        self._lock = RLock()

    def add(self, pipeline: Pipeline) -> None:
        with self._lock:
            self._items[pipeline.id] = pipeline

    def replace(self, pipeline: Pipeline) -> None:
        with self._lock:
            self._items[pipeline.id] = pipeline

    def get(self, pipeline_id: EntityId) -> Pipeline | None:
        with self._lock:
            return self._items.get(pipeline_id)

    def list_by_project(
        self, project_id: EntityId, offset: int, limit: int
    ) -> tuple[tuple[Pipeline, ...], int]:
        with self._lock:
            items = [
                item for item in self._items.values() if item.project_id == project_id
            ]
            return _page(items, offset, limit)

    def exists_name(self, project_id: EntityId, name: str) -> bool:
        normalized = name.strip().casefold()
        with self._lock:
            return any(
                item.project_id == project_id
                and item.name.strip().casefold() == normalized
                for item in self._items.values()
            )

    def delete(self, pipeline_id: EntityId) -> None:
        with self._lock:
            self._items.pop(pipeline_id, None)


class InMemoryPipelineComponentRepository:
    def __init__(self) -> None:
        self._items: dict[EntityId, PipelineComponent] = {}
        self._lock = RLock()

    def add(self, component: PipelineComponent) -> None:
        with self._lock:
            self._items[component.id] = component

    def save_current(self, component: PipelineComponent) -> PipelineComponent:
        with self._lock:
            current = max(
                (
                    item
                    for item in self._items.values()
                    if item.pipeline_id == component.pipeline_id
                ),
                key=lambda item: (item.created_at, str(item.id)),
                default=None,
            )
            saved = (
                replace(component, id=current.id, created_at=current.created_at)
                if current
                else component
            )
            self._items[saved.id] = saved
            return saved

    def options(self) -> dict[str, object]:
        languages_by_component = {
            component.value: [language.value for language in languages]
            for component, languages in SUPPORTED_LANGUAGES.items()
        }
        return {
            "components": [item.value for item in ComponentType],
            "languages": [item.value for item in ComponentLanguage],
            "languages_by_component": languages_by_component,
            "frameworks_by_component": {
                component: {
                    language: [
                        framework.value
                        for framework in SUPPORTED_FRAMEWORKS[
                            ComponentLanguage(language)
                        ]
                    ]
                    for language in languages
                }
                for component, languages in languages_by_component.items()
            },
            "artifact_types": [item.value for item in ArtifactType],
            "databases": [item.value for item in DatabaseType],
            "migration_tools_by_language": {
                language.value: [tool.value for tool in tools]
                for language, tools in SUPPORTED_MIGRATION_TOOLS.items()
            },
            "language_versions_by_language": {
                language.value: [version for version, _, _ in versions]
                for language, versions in SUPPORTED_LANGUAGE_VERSIONS.items()
            },
            "default_language_versions": {
                language.value: version
                for language, versions in SUPPORTED_LANGUAGE_VERSIONS.items()
                for version, _, is_default in versions
                if is_default
            },
            "default_dockerfile_directory": ".",
        }

    def default_language_version(self, language: ComponentLanguage) -> str | None:
        return next(
            (
                version
                for version, _, is_default in SUPPORTED_LANGUAGE_VERSIONS[language]
                if is_default
            ),
            None,
        )

    def supports_configuration(
        self,
        component: ComponentType,
        language: ComponentLanguage,
        framework: ComponentFramework,
        migration_tool: MigrationTool,
        language_version: str,
    ) -> bool:
        return (
            language in SUPPORTED_LANGUAGES[component]
            and framework in SUPPORTED_FRAMEWORKS[language]
            and migration_tool in SUPPORTED_MIGRATION_TOOLS[language]
            and any(
                version == language_version
                for version, _, _ in SUPPORTED_LANGUAGE_VERSIONS[language]
            )
        )

    def list_by_pipeline(
        self, pipeline_id: EntityId, offset: int, limit: int
    ) -> tuple[tuple[PipelineComponent, ...], int]:
        with self._lock:
            items = [
                item for item in self._items.values() if item.pipeline_id == pipeline_id
            ]
            return _page(items, offset, limit)


class InMemoryPipelineTriggerRepository:
    def __init__(self) -> None:
        self._items: dict[UUID, PipelineTrigger] = {}
        self._lock = RLock()
        self._deliveries: set[str] = set()

    def add(self, trigger: PipelineTrigger) -> None:
        with self._lock:
            self._items[trigger.id] = trigger

    def list_by_pipeline(
        self, pipeline_id: UUID, offset: int, limit: int
    ) -> tuple[tuple[PipelineTrigger, ...], int]:
        with self._lock:
            items = sorted(
                (
                    item
                    for item in self._items.values()
                    if item.pipeline_id == pipeline_id
                ),
                key=lambda item: (item.created_at, item.id),
            )
            return _page(items, offset, limit)

    def claim_delivery(self, pipeline_id: UUID, delivery_key: str) -> bool:
        key = f"{pipeline_id}:{delivery_key}"
        with self._lock:
            if key in self._deliveries:
                return False
            self._deliveries.add(key)
            return True


class InMemoryPipelineConfigRepository:
    def __init__(self) -> None:
        self._items: dict[EntityId, PipelineConfigVersion] = {}
        self._lock = RLock()

    def add(self, config: PipelineConfigVersion) -> None:
        with self._lock:
            self._items[config.id] = config

    def get(self, config_id: EntityId) -> PipelineConfigVersion | None:
        with self._lock:
            return self._items.get(config_id)

    def list_by_pipeline(
        self, pipeline_id: EntityId, offset: int, limit: int
    ) -> tuple[tuple[PipelineConfigVersion, ...], int]:
        with self._lock:
            items = sorted(
                (
                    item
                    for item in self._items.values()
                    if item.pipeline_id == pipeline_id
                ),
                key=lambda item: item.version,
                reverse=True,
            )
            return _page(list(items), offset, limit)

    def next_version(self, pipeline_id: EntityId) -> int:
        with self._lock:
            versions = [
                item.version
                for item in self._items.values()
                if item.pipeline_id == pipeline_id
            ]
            return max(versions, default=0) + 1

    def exists_hash(self, pipeline_id: EntityId, content_hash: str) -> bool:
        with self._lock:
            return any(
                item.pipeline_id == pipeline_id and item.content_hash == content_hash
                for item in self._items.values()
            )

    def get_by_hash(
        self, pipeline_id: EntityId, content_hash: str
    ) -> PipelineConfigVersion | None:
        with self._lock:
            return next(
                (
                    item
                    for item in self._items.values()
                    if item.pipeline_id == pipeline_id
                    and item.content_hash == content_hash
                ),
                None,
            )


class InMemoryResolvedDefinitionRepository:
    def __init__(self) -> None:
        self._by_config: dict[EntityId, ResolvedPipelineDefinition] = {}
        self._lock = RLock()

    def add(self, definition: ResolvedPipelineDefinition) -> None:
        # Key definitions by immutable config version so every historical run
        # resolves to the exact topology that was active when it was created.
        with self._lock:
            self._by_config[definition.config_version_id] = definition

    def get_by_config_version(
        self, config_version_id: EntityId
    ) -> ResolvedPipelineDefinition | None:
        with self._lock:
            return self._by_config.get(config_version_id)


class InMemoryPipelineRunRepository:
    def __init__(self) -> None:
        self._items: dict[EntityId, PipelineRun] = {}
        self._log_sequences: dict[EntityId, int] = {}
        self._run_log_sequences: dict[EntityId, int] = {}
        self._log_entries_by_id: dict[EntityId, StepLogEntry] = {}
        self._lock = RLock()

    def add(self, run: PipelineRun) -> None:
        with self._lock:
            self._items[run.id] = run

    def replace(self, run: PipelineRun) -> None:
        with self._lock:
            self._items[run.id] = run

    def normalize_release_eligible_status(self, run: PipelineRun) -> None:
        """Allow the validated FAILED-to-PASSED release handoff normalization."""
        with self._lock:
            self._items[run.id] = run

    def claim(self, run_id: EntityId) -> PipelineRun | None:
        with self._lock:
            run = self._items.get(run_id)
            if run is None or run.status is not ExecutionStatus.PENDING:
                return None
            claimed = transition(run, ExecutionStatus.QUEUED)
            self._items[run_id] = claimed
            return claimed

    def append_step_log_entries(
        self,
        run_id: EntityId,
        stage_run_id: EntityId,
        step_run_id: EntityId,
        entries: tuple[PendingStepLogEntry, ...],
    ) -> tuple[StepLogEntry, ...]:
        if not entries:
            return ()
        if any(entry.step_run_id != step_run_id for entry in entries):
            raise ValueError("step log entry belongs to another step run")
        with self._lock:
            run = self._items[run_id]
            stage = next(item for item in run.stages if item.id == stage_run_id)
            step = next(item for item in stage.steps if item.id == step_run_id)
            persisted: list[StepLogEntry] = []
            new_entries: list[StepLogEntry] = []
            for entry in entries:
                existing = self._log_entries_by_id.get(entry.id)
                if existing is not None:
                    if (
                        existing.pipeline_run_id != run_id
                        or existing.step_run_id != step_run_id
                        or existing.stream != entry.stream
                        or existing.content != entry.content
                    ):
                        raise ValueError(
                            "log record id was reused for different content"
                        )
                    persisted.append(existing)
                    continue
                sequence = self._log_sequences.get(step_run_id, 0) + 1
                run_sequence = self._run_log_sequences.get(run_id, 0) + 1
                stored = StepLogEntry(
                    id=entry.id,
                    pipeline_run_id=run_id,
                    step_run_id=step_run_id,
                    sequence=sequence,
                    run_sequence=run_sequence,
                    stream=entry.stream,
                    content=entry.content,
                    created_at=entry.created_at,
                )
                self._log_sequences[step_run_id] = sequence
                self._run_log_sequences[run_id] = run_sequence
                self._log_entries_by_id[entry.id] = stored
                new_entries.append(stored)
                persisted.append(stored)
            stdout = step.stdout + "".join(
                entry.content for entry in new_entries if entry.stream == "stdout"
            )
            stderr = step.stderr + "".join(
                entry.content for entry in new_entries if entry.stream == "stderr"
            )
            updated = replace(
                step,
                stdout=stdout,
                stderr=stderr,
                log_entries=step.log_entries + tuple(new_entries),
            )
            self._items[run_id] = run.replace_stage(stage.replace_step(updated))
            return tuple(persisted)

    def list_log_entries(
        self,
        run_id: EntityId,
        after_sequence: int,
        limit: int,
        step_run_id: EntityId | None = None,
        stage_run_id: EntityId | None = None,
    ) -> tuple[tuple[StepLogEntry, ...], bool]:
        with self._lock:
            run = self._items.get(run_id)
            if run is None:
                raise EntityNotFoundError("pipeline run", run_id)
            if step_run_id is not None and not any(
                step.id == step_run_id for stage in run.stages for step in stage.steps
            ):
                raise EntityNotFoundError("step run", step_run_id)
            stage_step_ids: set[EntityId] | None = None
            if stage_run_id is not None:
                stage = next(
                    (item for item in run.stages if item.id == stage_run_id), None
                )
                if stage is None:
                    raise EntityNotFoundError("stage run", stage_run_id)
                stage_step_ids = {step.id for step in stage.steps}
                if step_run_id is not None and step_run_id not in stage_step_ids:
                    raise EntityNotFoundError("step run", step_run_id)
            entries = sorted(
                (
                    entry
                    for entry in self._log_entries_by_id.values()
                    if entry.pipeline_run_id == run_id
                    and entry.run_sequence > after_sequence
                    and (stage_step_ids is None or entry.step_run_id in stage_step_ids)
                    and (step_run_id is None or entry.step_run_id == step_run_id)
                ),
                key=lambda entry: entry.run_sequence,
            )
            return tuple(entries[:limit]), len(entries) > limit

    def get(self, run_id: EntityId) -> PipelineRun | None:
        with self._lock:
            return self._items.get(run_id)

    def list_by_pipeline(
        self, pipeline_id: EntityId, offset: int, limit: int
    ) -> tuple[tuple[PipelineRun, ...], int]:
        with self._lock:
            items = sorted(
                (
                    item
                    for item in self._items.values()
                    if item.pipeline_id == pipeline_id
                ),
                key=lambda item: item.created_at,
                reverse=True,
            )
            return _page(list(items), offset, limit)


class InMemoryCredentialStore:
    def __init__(self) -> None:
        self._items: dict[UUID, RepositoryCredential] = {}
        self._lock = RLock()

    def add(self, credential: RepositoryCredential) -> None:
        with self._lock:
            if credential.id in self._items:
                raise ConflictError(
                    f"repository credential id already exists: {credential.id}"
                )
            self._items[credential.id] = credential

    def get(self, credential_id: UUID) -> RepositoryCredential | None:
        with self._lock:
            return self._items.get(credential_id)

    def list_by_pipeline(
        self, pipeline_id: UUID, offset: int, limit: int
    ) -> tuple[tuple[RepositoryCredential, ...], int]:
        with self._lock:
            items = [i for i in self._items.values() if i.pipeline_id == pipeline_id]
            return _page(items, offset, limit)


class InMemoryRepositoryStore:
    def __init__(self) -> None:
        self._items: dict[UUID, Repository] = {}
        self._lock = RLock()

    def add(self, repository: Repository) -> None:
        with self._lock:
            if any(
                item.pipeline_id == repository.pipeline_id
                and item.provider is repository.provider
                and item.external_id == repository.external_id
                for item in self._items.values()
            ):
                raise ConflictError("repository is already connected to this pipeline")
            self._items[repository.id] = repository

    def get(self, repository_id: UUID) -> Repository | None:
        with self._lock:
            return self._items.get(repository_id)

    def list_by_pipeline(
        self, pipeline_id: UUID, offset: int, limit: int
    ) -> tuple[tuple[Repository, ...], int]:
        with self._lock:
            items = [i for i in self._items.values() if i.pipeline_id == pipeline_id]
            return _page(items, offset, limit)


class StaticPipelineDirectory:
    """Test stand-in for the pipeline lookup: a fixed set of pipeline ids."""

    def __init__(self, pipeline_ids: set[UUID] | None = None) -> None:
        self.pipeline_ids = pipeline_ids if pipeline_ids is not None else set()

    def exists(self, pipeline_id: UUID) -> bool:
        return pipeline_id in self.pipeline_ids
