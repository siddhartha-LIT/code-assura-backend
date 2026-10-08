from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum

from app.domain.common.identifiers import EntityId, new_entity_id
from app.domain.common.validation import require_text
from app.domain.pipelines.paths import validate_dockerfile_directory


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

# Runtime versions per language, newest first; the first entry flagged True is
# the default. Each version maps to the CI runner image that executes it.
# For react the version is the Node.js runtime major version.
SUPPORTED_LANGUAGE_VERSIONS: dict[
    ComponentLanguage, tuple[tuple[str, str, bool], ...]
] = {
    ComponentLanguage.PYTHON: (
        ("3.14", "python:3.14-slim", False),
        ("3.13", "python:3.13-slim", True),
        ("3.12", "python:3.12-slim", False),
        ("3.11", "python:3.11-slim", False),
    ),
    ComponentLanguage.REACT: (
        ("24", "node:24-bookworm-slim", True),
        ("22", "node:22-bookworm-slim", False),
        ("20", "node:20-bookworm-slim", False),
    ),
    ComponentLanguage.JAVA: (
        ("25", "eclipse-temurin:25-jdk", False),
        ("21", "eclipse-temurin:21-jdk", True),
        ("17", "eclipse-temurin:17-jdk", False),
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
    language_version: str
    dockerfile_directory: str = "."
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    id: EntityId = field(default_factory=new_entity_id)

    def __post_init__(self) -> None:
        require_text(self.framework.value, "framework")
        require_text(self.language_version, "language_version")
        object.__setattr__(
            self,
            "dockerfile_directory",
            validate_dockerfile_directory(self.dockerfile_directory),
        )
