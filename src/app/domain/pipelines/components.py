from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum

from app.domain.common.identifiers import EntityId, new_entity_id
from app.domain.common.validation import require_text


class ComponentType(StrEnum):
    BACKEND = "backend"
    FRONTEND = "frontend"


class ComponentLanguage(StrEnum):
    PYTHON = "python"
    REACT = "react"
    JAVA = "java"


class ComponentFramework(StrEnum):
    FASTAPI = "FastAPI"
    DJANGO = "Django"
    FLASK = "Flask"
    NEXT_JS = "Next.js"
    VITE = "Vite"
    SPRING_BOOT = "Spring Boot"
    QUARKUS = "Quarkus"


class DatabaseType(StrEnum):
    POSTGRESQL = "PostgreSQL"
    MYSQL = "MySQL"
    MONGODB = "MongoDB"


class MigrationTool(StrEnum):
    ALEMBIC = "Alembic"
    PRISMA = "Prisma"
    DRIZZLE = "Drizzle"
    FLYWAY = "Flyway"
    LIQUIBASE = "Liquibase"


class ArtifactType(StrEnum):
    OCI_CONTAINER = "oci_container"


SUPPORTED_LANGUAGES = {
    ComponentType.BACKEND: (ComponentLanguage.PYTHON, ComponentLanguage.JAVA),
    ComponentType.FRONTEND: (ComponentLanguage.REACT,),
}

SUPPORTED_FRAMEWORKS = {
    ComponentLanguage.PYTHON: (
        ComponentFramework.FASTAPI,
        ComponentFramework.DJANGO,
        ComponentFramework.FLASK,
    ),
    ComponentLanguage.REACT: (
        ComponentFramework.NEXT_JS,
        ComponentFramework.VITE,
    ),
    ComponentLanguage.JAVA: (
        ComponentFramework.SPRING_BOOT,
        ComponentFramework.QUARKUS,
    ),
}

SUPPORTED_MIGRATION_TOOLS = {
    ComponentLanguage.PYTHON: (MigrationTool.ALEMBIC,),
    ComponentLanguage.REACT: (MigrationTool.PRISMA, MigrationTool.DRIZZLE),
    ComponentLanguage.JAVA: (MigrationTool.FLYWAY, MigrationTool.LIQUIBASE),
}


@dataclass(frozen=True, slots=True)
class PipelineComponent:
    pipeline_id: EntityId
    component: ComponentType
    language: ComponentLanguage
    framework: ComponentFramework
    artifact_type: ArtifactType
    database: DatabaseType
    migration_tool: MigrationTool
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    id: EntityId = field(default_factory=new_entity_id)

    def __post_init__(self) -> None:
        require_text(self.framework.value, "framework")
