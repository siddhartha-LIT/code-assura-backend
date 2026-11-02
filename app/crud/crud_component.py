from sqlalchemy import exists, select, text
from sqlalchemy.orm import Session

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
from app.models.component import (
    PipelineComponentModel,
    SupportedComponentLanguageModel,
    SupportedLanguageFrameworkModel,
    SupportedLanguageMigrationToolModel,
    SupportedLanguageVersionModel,
)


def _to_domain(row: PipelineComponentModel) -> PipelineComponent:
    return PipelineComponent(
        id=EntityId(row.id),
        pipeline_id=EntityId(row.pipeline_id),
        component=ComponentType(row.component),
        language=ComponentLanguage(row.language),
        framework=ComponentFramework(row.framework),
        artifact_type=ArtifactType(row.artifact_type),
        database=DatabaseType(row.database),
        migration_tool=MigrationTool(row.migration_tool),
        language_version=row.language_version,
        dockerfile_directory=row.dockerfile_directory,
        created_at=row.created_at,
    )


class SqlPipelineComponentRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, component: PipelineComponent) -> None:
        self._session.add(
            PipelineComponentModel(
                id=str(component.id),
                pipeline_id=str(component.pipeline_id),
                component=component.component,
                language=component.language,
                framework=component.framework,
                artifact_type=component.artifact_type,
                database=component.database,
                migration_tool=component.migration_tool,
                language_version=component.language_version,
                dockerfile_directory=component.dockerfile_directory,
                created_at=component.created_at,
            )
        )
        self._session.commit()

    def save_current(self, component: PipelineComponent) -> PipelineComponent:
        # Serialize configuration edits per pipeline without requiring a schema
        # migration. The current component keeps its stable ID and bindings.
        self._session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:pipeline_id))"),
            {"pipeline_id": str(component.pipeline_id)},
        )
        row = self._session.scalar(
            select(PipelineComponentModel)
            .where(PipelineComponentModel.pipeline_id == str(component.pipeline_id))
            .order_by(
                PipelineComponentModel.created_at.desc(),
                PipelineComponentModel.id.desc(),
            )
            .limit(1)
        )
        if row is None:
            row = PipelineComponentModel(
                id=str(component.id),
                pipeline_id=str(component.pipeline_id),
                created_at=component.created_at,
            )
            self._session.add(row)
        row.component = component.component
        row.language = component.language
        row.framework = component.framework
        row.artifact_type = component.artifact_type
        row.database = component.database
        row.migration_tool = component.migration_tool
        row.language_version = component.language_version
        row.dockerfile_directory = component.dockerfile_directory
        self._session.commit()
        self._session.refresh(row)
        return _to_domain(row)

    def list_by_pipeline(
        self, pipeline_id: EntityId, offset: int, limit: int
    ) -> tuple[tuple[PipelineComponent, ...], int]:
        query = self._session.query(PipelineComponentModel).filter(
            PipelineComponentModel.pipeline_id == str(pipeline_id)
        )
        total = query.count()
        rows = (
            query.order_by(PipelineComponentModel.created_at)
            .offset(offset)
            .limit(limit)
            .all()
        )
        return tuple(_to_domain(row) for row in rows), total

    def options(self) -> dict[str, object]:
        enum_rows = self._session.execute(
            text(
                "SELECT t.typname, e.enumlabel "
                "FROM pg_type AS t "
                "JOIN pg_enum AS e ON e.enumtypid = t.oid "
                "JOIN pg_namespace AS n ON n.oid = t.typnamespace "
                "WHERE n.nspname = :schema "
                "AND t.typname IN ("
                "'pipeline_component_type', "
                "'pipeline_component_language', "
                "'pipeline_artifact_type', "
                "'pipeline_component_framework', "
                "'pipeline_database_type', "
                "'pipeline_migration_tool') "
                "ORDER BY t.typname, e.enumsortorder"
            ),
            {"schema": "oltp"},
        ).all()
        enum_values: dict[str, list[str]] = {
            "pipeline_component_type": [],
            "pipeline_component_language": [],
            "pipeline_artifact_type": [],
            "pipeline_component_framework": [],
            "pipeline_database_type": [],
            "pipeline_migration_tool": [],
        }
        for enum_name, enum_label in enum_rows:
            enum_values[enum_name].append(enum_label)

        supported_rows = self._session.query(SupportedComponentLanguageModel).all()
        supported_pairs = {
            (row.component.value, row.language.value) for row in supported_rows
        }
        languages_by_component: dict[str, list[str]] = {
            component: [
                language
                for language in enum_values["pipeline_component_language"]
                if (component, language) in supported_pairs
            ]
            for component in enum_values["pipeline_component_type"]
        }
        framework_pairs = {
            (row.language.value, row.framework.value)
            for row in self._session.query(SupportedLanguageFrameworkModel).all()
        }
        migration_tool_pairs = {
            (row.language.value, row.migration_tool.value)
            for row in self._session.query(SupportedLanguageMigrationToolModel).all()
        }
        frameworks_by_component: dict[str, dict[str, list[str]]] = {}
        migration_tools_by_language: dict[str, list[str]] = {}
        for component, languages in languages_by_component.items():
            frameworks_by_component[component] = {}
            for language in languages:
                frameworks_by_component[component][language] = [
                    framework
                    for framework in enum_values["pipeline_component_framework"]
                    if (language, framework) in framework_pairs
                ]
        for language in enum_values["pipeline_component_language"]:
            migration_tools_by_language[language] = [
                tool
                for tool in enum_values["pipeline_migration_tool"]
                if (language, tool) in migration_tool_pairs
            ]

        language_versions: dict[str, list[str]] = {
            language: [] for language in enum_values["pipeline_component_language"]
        }
        default_language_versions: dict[str, str] = {}
        version_rows = (
            self._session.query(SupportedLanguageVersionModel)
            .order_by(SupportedLanguageVersionModel.sort_order)
            .all()
        )
        for row in version_rows:
            language_versions.setdefault(row.language.value, []).append(row.version)
            if row.is_default:
                default_language_versions[row.language.value] = row.version

        return {
            "components": enum_values["pipeline_component_type"],
            "languages": enum_values["pipeline_component_language"],
            "languages_by_component": languages_by_component,
            "artifact_types": enum_values["pipeline_artifact_type"],
            "frameworks_by_component": frameworks_by_component,
            "databases": enum_values["pipeline_database_type"],
            "migration_tools_by_language": migration_tools_by_language,
            "language_versions_by_language": language_versions,
            "default_language_versions": default_language_versions,
            "default_dockerfile_directory": ".",
        }

    def default_language_version(self, language: ComponentLanguage) -> str | None:
        return self._session.scalar(
            select(SupportedLanguageVersionModel.version).where(
                SupportedLanguageVersionModel.language == language,
                SupportedLanguageVersionModel.is_default.is_(True),
            )
        )

    def supports_configuration(
        self,
        component: ComponentType,
        language: ComponentLanguage,
        framework: ComponentFramework,
        migration_tool: MigrationTool,
        language_version: str,
    ) -> bool:
        # All compatibility checks are evaluated in a single round trip.
        checks = self._session.execute(
            select(
                exists().where(
                    SupportedComponentLanguageModel.component == component,
                    SupportedComponentLanguageModel.language == language,
                ),
                exists().where(
                    SupportedLanguageFrameworkModel.language == language,
                    SupportedLanguageFrameworkModel.framework == framework,
                ),
                exists().where(
                    SupportedLanguageMigrationToolModel.language == language,
                    SupportedLanguageMigrationToolModel.migration_tool
                    == migration_tool,
                ),
                exists().where(
                    SupportedLanguageVersionModel.language == language,
                    SupportedLanguageVersionModel.version == language_version,
                ),
            )
        ).one()
        return all(checks)
