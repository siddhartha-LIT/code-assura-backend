from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.domain.pipelines.components import (
    ArtifactType,
    ComponentFramework,
    ComponentLanguage,
    ComponentType,
    DatabaseType,
    MigrationTool,
)

component_type_enum = Enum(
    ComponentType,
    name="pipeline_component_type",
    schema=Base.metadata.schema,
    values_callable=lambda enum_type: [item.value for item in enum_type],
)
component_language_enum = Enum(
    ComponentLanguage,
    name="pipeline_component_language",
    schema=Base.metadata.schema,
    values_callable=lambda enum_type: [item.value for item in enum_type],
)
artifact_type_enum = Enum(
    ArtifactType,
    name="pipeline_artifact_type",
    schema=Base.metadata.schema,
    values_callable=lambda enum_type: [item.value for item in enum_type],
)
component_framework_enum = Enum(
    ComponentFramework,
    name="pipeline_component_framework",
    schema=Base.metadata.schema,
    values_callable=lambda enum_type: [item.value for item in enum_type],
)
database_type_enum = Enum(
    DatabaseType,
    name="pipeline_database_type",
    schema=Base.metadata.schema,
    values_callable=lambda enum_type: [item.value for item in enum_type],
)
migration_tool_enum = Enum(
    MigrationTool,
    name="pipeline_migration_tool",
    schema=Base.metadata.schema,
    values_callable=lambda enum_type: [item.value for item in enum_type],
)


def _qualified(table_column: str) -> str:
    schema = Base.metadata.schema
    return f"{schema}.{table_column}" if schema else table_column


class PipelineComponentModel(Base):
    __tablename__ = "pipeline_components"
    # The database itself guarantees every component targets a catalogued
    # runtime, so a CI run can always resolve its runner image.
    __table_args__ = (
        ForeignKeyConstraint(
            ["language", "language_version"],
            [
                _qualified("supported_language_versions.language"),
                _qualified("supported_language_versions.version"),
            ],
            name="fk_pipeline_components_language_version",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    pipeline_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("pipelines.id"), nullable=False, index=True
    )
    component: Mapped[ComponentType] = mapped_column(
        component_type_enum, nullable=False
    )
    language: Mapped[ComponentLanguage] = mapped_column(
        component_language_enum, nullable=False
    )
    framework: Mapped[ComponentFramework] = mapped_column(
        component_framework_enum, nullable=False
    )
    artifact_type: Mapped[ArtifactType] = mapped_column(
        artifact_type_enum, nullable=False
    )
    database: Mapped[DatabaseType] = mapped_column(database_type_enum, nullable=False)
    migration_tool: Mapped[MigrationTool] = mapped_column(
        migration_tool_enum, nullable=False
    )
    language_version: Mapped[str] = mapped_column(String(20), nullable=False)
    dockerfile_directory: Mapped[str] = mapped_column(
        String(512), nullable=False, default=".", server_default="."
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class SupportedComponentLanguageModel(Base):
    __tablename__ = "supported_component_languages"

    component: Mapped[ComponentType] = mapped_column(
        component_type_enum, primary_key=True
    )
    language: Mapped[ComponentLanguage] = mapped_column(
        component_language_enum, primary_key=True
    )


class SupportedLanguageFrameworkModel(Base):
    __tablename__ = "supported_language_frameworks"

    language: Mapped[ComponentLanguage] = mapped_column(
        component_language_enum, primary_key=True
    )
    framework: Mapped[ComponentFramework] = mapped_column(
        component_framework_enum, primary_key=True
    )


class SupportedLanguageMigrationToolModel(Base):
    __tablename__ = "supported_language_migration_tools"

    language: Mapped[ComponentLanguage] = mapped_column(
        component_language_enum, primary_key=True
    )
    migration_tool: Mapped[MigrationTool] = mapped_column(
        migration_tool_enum, primary_key=True
    )


class SupportedLanguageVersionModel(Base):
    __tablename__ = "supported_language_versions"
    __table_args__ = (
        Index(
            "uq_supported_language_versions_default",
            "language",
            unique=True,
            postgresql_where=text("is_default"),
            sqlite_where=text("is_default"),
        ),
    )

    language: Mapped[ComponentLanguage] = mapped_column(
        component_language_enum, primary_key=True
    )
    version: Mapped[str] = mapped_column(String(20), primary_key=True)
    runtime_image: Mapped[str] = mapped_column(String(255), nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False)
