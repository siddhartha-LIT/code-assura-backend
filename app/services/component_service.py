from app.core.exceptions import (
    EntityNotFoundError,
)
from app.domain.common.errors import DomainValidationError
from app.domain.common.identifiers import EntityId
from app.domain.pipelines.components import (
    ArtifactType,
    ComponentFramework,
    ComponentLanguage,
    ComponentType,
    DatabaseType,
    MigrationTool,
    PipelineComponent,
)
from app.services.ports import (
    PipelineComponentRepositoryPort,
    PipelineRepositoryPort,
)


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
        language_version: str | None = None,
        dockerfile_directory: str = ".",
    ) -> PipelineComponent:
        if self._pipelines.get(pipeline_id) is None:
            raise EntityNotFoundError("pipeline", pipeline_id)
        if language_version is None:
            language_version = self._components.default_language_version(language)
            if language_version is None:
                raise DomainValidationError(
                    f"no default runtime version is configured for {language.value}"
                )
        if not self._components.supports_configuration(
            component, language, framework, migration_tool, language_version
        ):
            raise DomainValidationError(
                "framework, migration tool or language version is not supported "
                f"for the selected component and language "
                f"({component.value}/{language.value} {language_version})"
            )
        record = PipelineComponent(
            pipeline_id=pipeline_id,
            component=component,
            language=language,
            framework=framework,
            artifact_type=artifact_type,
            database=database,
            migration_tool=migration_tool,
            language_version=language_version,
            dockerfile_directory=dockerfile_directory,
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
