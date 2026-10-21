"""SQL-backed repository adapter for the Projects module."""

from uuid import UUID

from sqlalchemy.orm import Session

from app.domain.common.identifiers import EntityId
from app.domain.projects.models import Project, ProjectStatus
from app.models.project import ProjectModel


def _to_domain(row: ProjectModel) -> Project:
    return Project(
        id=EntityId(row.id),
        name=row.name,
        description=row.description,
        status=ProjectStatus(row.status),
        created_at=row.created_at,
        organization_id=row.organization_id,
    )


def _to_row(project: Project) -> ProjectModel:
    return ProjectModel(
        id=str(project.id),
        name=project.name,
        description=project.description,
        status=project.status.value,
        created_at=project.created_at,
        organization_id=project.organization_id,
    )


class SqlProjectRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, project: Project) -> None:
        self._session.add(_to_row(project))
        self._session.commit()

    def get(self, project_id: EntityId) -> Project | None:
        row = self._session.get(ProjectModel, str(project_id))
        return _to_domain(row) if row else None

    def list(self, offset: int, limit: int) -> tuple[tuple[Project, ...], int]:
        total = self._session.query(ProjectModel).count()
        rows = self._session.query(ProjectModel).offset(offset).limit(limit).all()
        return tuple(_to_domain(r) for r in rows), total

    def exists_name(self, name: str) -> bool:
        normalized = name.strip().lower()
        return (
            self._session.query(ProjectModel)
            .filter(ProjectModel.name.ilike(normalized))
            .first()
            is not None
        )

    def get_for_organization(
        self, project_id: EntityId, organization_id: UUID
    ) -> Project | None:
        row = (
            self._session.query(ProjectModel)
            .filter(
                ProjectModel.id == str(project_id),
                ProjectModel.organization_id == organization_id,
            )
            .first()
        )
        return _to_domain(row) if row else None

    def list_for_organization(
        self, organization_id: UUID, offset: int, limit: int
    ) -> tuple[tuple[Project, ...], int]:
        query = self._session.query(ProjectModel).filter(
            ProjectModel.organization_id == organization_id
        )
        total = query.count()
        rows = query.offset(offset).limit(limit).all()
        return tuple(_to_domain(row) for row in rows), total

    def exists_name_for_organization(
        self, organization_id: UUID, name: str
    ) -> bool:
        normalized = name.strip().lower()
        return (
            self._session.query(ProjectModel)
            .filter(
                ProjectModel.organization_id == organization_id,
                ProjectModel.name.ilike(normalized),
            )
            .first()
            is not None
        )

    def update_status(self, project_id: EntityId, status: ProjectStatus) -> None:
        row = self._session.get(ProjectModel, str(project_id))
        if row:
            row.status = status.value
            self._session.commit()
