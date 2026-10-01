import json
from dataclasses import replace
from hashlib import sha256
from typing import Any

from app.application.errors import (
    ConflictError,
    EntityNotFoundError,
    OperationNotReadyError,
    UnsupportedOperationError,
)
from app.application.ports import (
    PipelineComponentRepositoryPort,
    PipelineConfigRepositoryPort,
    PipelineDefinitionResolverPort,
    PipelineRepositoryPort,
    PipelineRunRepositoryPort,
    ProjectRepositoryPort,
    RepositoryConnectionRepositoryPort,
    ResolvedDefinitionRepositoryPort,
)
from app.domain.common.errors import DomainValidationError
from app.domain.common.identifiers import EntityId, new_entity_id
from app.domain.pipelines.components import (
    ArtifactType,
    ComponentFramework,
    ComponentLanguage,
    ComponentType,
    DatabaseType,
    MigrationTool,
    PipelineComponent,
)
from app.domain.pipelines.definitions import ResolvedPipelineDefinition
from app.domain.pipelines.models import (
    Pipeline,
    PipelineConfigVersion,
    PipelineDefinitionMode,
)
from app.domain.projects.models import Project, ProjectStatus
from app.domain.repositories.models import Repository
from app.domain.runs.models import PipelineRun, StageRun, StepRun


class ProjectService:
    def __init__(self, projects: ProjectRepositoryPort) -> None:
        self._projects = projects

    def create(self, name: str, description: str = "") -> Project:
        if self._projects.exists_name(name):
            raise ConflictError(f"project name already exists: {name}")
        project = Project(name=name, description=description)
        self._projects.add(project)
        return project

    def get(self, project_id: EntityId) -> Project:
        project = self._projects.get(project_id)
        if project is None:
            raise EntityNotFoundError("project", project_id)
        return project

    def list(self, offset: int, limit: int) -> tuple[tuple[Project, ...], int]:
        return self._projects.list(offset, limit)

    def update_status(self, project_id: EntityId, status: ProjectStatus) -> None:
        """Update the project status (called after pipeline runs complete)."""
        project = self._projects.get(project_id)
        if project is None:
            raise EntityNotFoundError("project", project_id)
        self._projects.update_status(project_id, status)


class RepositoryConnectionService:
    def __init__(
        self,
        repositories: RepositoryConnectionRepositoryPort,
        pipelines: PipelineRepositoryPort,
    ) -> None:
        self._repositories = repositories
        self._pipelines = pipelines

    def create(
        self,
        pipeline_id: EntityId,
        provider: str,
        external_id: str,
        full_name: str,
        default_branch: str,
        repository_url: str | None = None,
    ) -> Repository:
        if self._pipelines.get(pipeline_id) is None:
            raise EntityNotFoundError("pipeline", pipeline_id)
        if self._repositories.exists_external(pipeline_id, provider, external_id):
            raise ConflictError(
                "repository connection already exists for this pipeline"
            )
        repository = Repository(
            pipeline_id=pipeline_id,
            provider=provider,
            external_id=external_id,
            full_name=full_name,
            default_branch=default_branch,
            repository_url=repository_url,
        )
        self._repositories.add(repository)
        return repository

    def get(self, repository_id: EntityId) -> Repository:
        repository = self._repositories.get(repository_id)
        if repository is None:
            raise EntityNotFoundError("repository", repository_id)
        return repository

    def list(
        self, pipeline_id: EntityId, offset: int, limit: int
    ) -> tuple[tuple[Repository, ...], int]:
        if self._pipelines.get(pipeline_id) is None:
            raise EntityNotFoundError("pipeline", pipeline_id)
        return self._repositories.list_by_pipeline(pipeline_id, offset, limit)


class PipelineService:
    def __init__(
        self,
        pipelines: PipelineRepositoryPort,
        projects: ProjectRepositoryPort,
    ) -> None:
        self._pipelines = pipelines
        self._projects = projects

    def create(
        self, project_id: EntityId, name: str, description: str = ""
    ) -> Pipeline:
        if self._projects.get(project_id) is None:
            raise EntityNotFoundError("project", project_id)
        if self._pipelines.exists_name(project_id, name):
            raise ConflictError(f"pipeline name already exists: {name}")
        pipeline = Pipeline(project_id=project_id, name=name, description=description)
        self._pipelines.add(pipeline)
        return pipeline

    def get(self, pipeline_id: EntityId) -> Pipeline:
        pipeline = self._pipelines.get(pipeline_id)
        if pipeline is None:
            raise EntityNotFoundError("pipeline", pipeline_id)
        return pipeline

    def list(
        self, project_id: EntityId, offset: int, limit: int
    ) -> tuple[tuple[Pipeline, ...], int]:
        if self._projects.get(project_id) is None:
            raise EntityNotFoundError("project", project_id)
        return self._pipelines.list_by_project(project_id, offset, limit)


class PipelineComponentService:
    def __init__(
        self,
        components: PipelineComponentRepositoryPort,
        pipelines: PipelineRepositoryPort,
    ) -> None:
        self._components = components
        self._pipelines = pipelines

    def create(
        self,
        pipeline_id: EntityId,
        component: ComponentType,
        language: ComponentLanguage,
        framework: ComponentFramework,
        artifact_type: ArtifactType,
        database: DatabaseType,
        migration_tool: MigrationTool,
    ) -> PipelineComponent:
        if self._pipelines.get(pipeline_id) is None:
            raise EntityNotFoundError("pipeline", pipeline_id)
        if not self._components.supports_configuration(
            component, language, framework, migration_tool
        ):
            raise DomainValidationError(
                "framework or migration tool is not supported for the selected "
                f"component and language ({component.value}/{language.value})"
            )
        record = PipelineComponent(
            pipeline_id=pipeline_id,
            component=component,
            language=language,
            framework=framework,
            artifact_type=artifact_type,
            database=database,
            migration_tool=migration_tool,
        )
        self._components.add(record)
        return record

    def options(self) -> dict[str, object]:
        return self._components.options()

    def list(
        self, pipeline_id: EntityId, offset: int, limit: int
    ) -> tuple[tuple[PipelineComponent, ...], int]:
        if self._pipelines.get(pipeline_id) is None:
            raise EntityNotFoundError("pipeline", pipeline_id)
        return self._components.list_by_pipeline(pipeline_id, offset, limit)


# Publishes immutable configuration snapshots and resolves their executable
# topology before allowing a pipeline to reference them as current.
class PipelineConfigService:
    def __init__(
        self,
        configs: PipelineConfigRepositoryPort,
        definitions: ResolvedDefinitionRepositoryPort,
        pipelines: PipelineRepositoryPort,
        resolver: PipelineDefinitionResolverPort,
    ) -> None:
        self._configs = configs
        self._definitions = definitions
        self._pipelines = pipelines
        self._resolver = resolver

    def publish(
        self,
        pipeline_id: EntityId,
        definition_mode: PipelineDefinitionMode,
        configuration: dict[str, Any],
        schema_version: str = "1",
    ) -> PipelineConfigVersion:
        pipeline = self._pipelines.get(pipeline_id)
        if pipeline is None:
            raise EntityNotFoundError("pipeline", pipeline_id)
        if definition_mode is not PipelineDefinitionMode.STANDARD_TEMPLATE:
            raise UnsupportedOperationError("Advanced DevOps YAML is not supported")
        canonical = json.dumps(
            configuration, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
        content_hash = sha256(canonical.encode("utf-8")).hexdigest()
        if self._configs.exists_hash(pipeline_id, content_hash):
            raise ConflictError("an identical pipeline configuration already exists")
        config = PipelineConfigVersion(
            pipeline_id=pipeline_id,
            version=self._configs.next_version(pipeline_id),
            definition_mode=definition_mode,
            canonical_definition=canonical,
            content_hash=content_hash,
            schema_version=schema_version,
        )

        # Resolve before storing or activating the config. Invalid structure
        # therefore cannot become the pipeline's current configuration.
        resolved = self._resolver.resolve(config)

        # Store both immutable records only after full structural and DAG
        # validation succeeds; make the config active as the final operation.
        self._configs.add(config)
        self._definitions.add(resolved)
        self._pipelines.replace(replace(pipeline, current_config_version_id=config.id))
        return config

    def get(self, config_id: EntityId) -> PipelineConfigVersion:
        config = self._configs.get(config_id)
        if config is None:
            raise EntityNotFoundError("pipeline configuration version", config_id)
        return config

    def list(
        self, pipeline_id: EntityId, offset: int, limit: int
    ) -> tuple[tuple[PipelineConfigVersion, ...], int]:
        if self._pipelines.get(pipeline_id) is None:
            raise EntityNotFoundError("pipeline", pipeline_id)
        return self._configs.list_by_pipeline(pipeline_id, offset, limit)

    def register_resolved_definition(
        self, definition: ResolvedPipelineDefinition
    ) -> ResolvedPipelineDefinition:
        self.get(definition.config_version_id)
        if self._definitions.get_by_config_version(definition.config_version_id):
            raise ConflictError(
                "configuration version already has a resolved definition"
            )
        self._definitions.add(definition)
        return definition

    def get_resolved_definition(
        self, config_version_id: EntityId
    ) -> ResolvedPipelineDefinition:
        self.get(config_version_id)
        # Resolved definitions are backend-derived and read-only to API clients.
        definition = self._definitions.get_by_config_version(config_version_id)
        if definition is None:
            raise EntityNotFoundError(
                "resolved pipeline definition for configuration", config_version_id
            )
        return definition


# Materializes runtime entities from an already resolved immutable definition.
# This service deliberately does not invoke the execution engine.
class PipelineRunService:
    def __init__(
        self,
        runs: PipelineRunRepositoryPort,
        pipelines: PipelineRepositoryPort,
        configs: PipelineConfigRepositoryPort,
        definitions: ResolvedDefinitionRepositoryPort,
    ) -> None:
        self._runs = runs
        self._pipelines = pipelines
        self._configs = configs
        self._definitions = definitions

    def create(
        self,
        pipeline_id: EntityId,
        config_version_id: EntityId | None = None,
        source_commit: str | None = None,
        source_branch: str | None = None,
        trigger_type: str | None = None,
        triggered_by: str | None = None,
    ) -> PipelineRun:
        # Run creation materializes PENDING runtime state only. Command
        # execution starts separately through POST /runs/{run_id}/execute.
        pipeline = self._pipelines.get(pipeline_id)
        if pipeline is None:
            raise EntityNotFoundError("pipeline", pipeline_id)
        selected_config_id = config_version_id or pipeline.current_config_version_id
        if selected_config_id is None:
            raise OperationNotReadyError("pipeline has no published configuration")
        config = self._configs.get(selected_config_id)
        if config is None:
            raise EntityNotFoundError(
                "pipeline configuration version", selected_config_id
            )
        if config.pipeline_id != pipeline_id:
            raise ConflictError("configuration version belongs to another pipeline")
        definition = self._definitions.get_by_config_version(selected_config_id)
        if definition is None:
            raise OperationNotReadyError("pipeline configuration has not been resolved")

        run_id = new_entity_id()
        stage_runs: list[StageRun] = []
        for stage_definition in sorted(definition.stages, key=lambda item: item.order):
            stage_run_id = new_entity_id()
            steps = tuple(
                StepRun(
                    stage_run_id=stage_run_id,
                    step_definition_id=step.step_id,
                )
                for step in sorted(stage_definition.steps, key=lambda item: item.order)
            )
            stage_runs.append(
                StageRun(
                    pipeline_run_id=run_id,
                    stage_definition_id=stage_definition.stage_id,
                    steps=steps,
                    id=stage_run_id,
                )
            )
        run = PipelineRun(
            pipeline_id=pipeline_id,
            config_version=config,
            resolved_definition=definition,
            stages=tuple(stage_runs),
            source_commit=source_commit,
            source_branch=source_branch,
            trigger_type=trigger_type,
            triggered_by=triggered_by,
            id=run_id,
        )
        self._runs.add(run)
        return run

    def get(self, run_id: EntityId) -> PipelineRun:
        run = self._runs.get(run_id)
        if run is None:
            raise EntityNotFoundError("pipeline run", run_id)
        return run

    def list(
        self, pipeline_id: EntityId, offset: int, limit: int
    ) -> tuple[tuple[PipelineRun, ...], int]:
        if self._pipelines.get(pipeline_id) is None:
            raise EntityNotFoundError("pipeline", pipeline_id)
        return self._runs.list_by_pipeline(pipeline_id, offset, limit)

    def stage(self, run_id: EntityId, stage_definition_id: str) -> StageRun:
        run = self.get(run_id)
        for stage in run.stages:
            if stage.stage_definition_id == stage_definition_id:
                return stage
        raise EntityNotFoundError("stage run", stage_definition_id)

    def step(
        self, run_id: EntityId, stage_definition_id: str, step_definition_id: str
    ) -> StepRun:
        stage = self.stage(run_id, stage_definition_id)
        for step in stage.steps:
            if step.step_definition_id == step_definition_id:
                return step
        raise EntityNotFoundError("step run", step_definition_id)
