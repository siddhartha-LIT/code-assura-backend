from datetime import datetime

from sqlalchemy import DateTime, Enum, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.domain.pipelines.components import (
    ArtifactType,
    ComponentFramework,
    ComponentLanguage,
    ComponentType,
    DatabaseType,
    MigrationTool,
)

from .base import Base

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


class PipelineComponentModel(Base):
    __tablename__ = "pipeline_components"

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
