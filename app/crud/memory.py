from dataclasses import replace
from threading import RLock
from typing import TypeVar
from uuid import UUID

from app.core.exceptions import ConflictError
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
from app.domain.runs.models import PipelineRun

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


class InMemoryPipelineComponentRepository:
    def __init__(self) -> None:
        self._items: dict[EntityId, PipelineComponent] = {}
        self._lock = RLock()

    def add(self, component: PipelineComponent) -> None:
        with self._lock:
            self._items[component.id] = component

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
        self._lock = RLock()

    def add(self, run: PipelineRun) -> None:
        with self._lock:
            self._items[run.id] = run

    def replace(self, run: PipelineRun) -> None:
        with self._lock:
            self._items[run.id] = run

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
