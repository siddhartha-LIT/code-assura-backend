from app.core.exceptions import (
    ConflictError,
    EntityNotFoundError,
)
from app.domain.common.identifiers import EntityId
from app.domain.projects.models import Project, ProjectStatus
from app.services.ports import (
    ProjectRepositoryPort,
)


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
