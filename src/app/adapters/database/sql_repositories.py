"""SQL-backed repository adapter for the Repositories (source-code connections) module."""

from sqlalchemy.orm import Session

from app.adapters.database.repositories import RepositoryModel
from app.domain.common.identifiers import EntityId
from app.domain.repositories.models import Repository


def _to_domain(row: RepositoryModel) -> Repository:
    return Repository(
        id=EntityId(row.id),
        pipeline_id=EntityId(row.pipeline_id),
        provider=row.provider,
        external_id=row.external_id,
        full_name=row.full_name,
        default_branch=row.default_branch,
        repository_url=row.repository_url,
        created_at=row.created_at,
    )


def _to_row(repo: Repository) -> RepositoryModel:
    return RepositoryModel(
        id=str(repo.id),
        pipeline_id=str(repo.pipeline_id),
        provider=repo.provider,
        external_id=repo.external_id,
        full_name=repo.full_name,
        default_branch=repo.default_branch,
        repository_url=repo.repository_url,
        created_at=repo.created_at,
    )


class SqlRepositoryConnectionRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, repository: Repository) -> None:
        self._session.add(_to_row(repository))
        self._session.commit()

    def get(self, repository_id: EntityId) -> Repository | None:
        row = self._session.get(RepositoryModel, str(repository_id))
        return _to_domain(row) if row else None

    def list_by_pipeline(
        self, pipeline_id: EntityId, offset: int, limit: int
    ) -> tuple[tuple[Repository, ...], int]:
        query = self._session.query(RepositoryModel).filter(
            RepositoryModel.pipeline_id == str(pipeline_id)
        )
        total = query.count()
        rows = query.offset(offset).limit(limit).all()
        return tuple(_to_domain(r) for r in rows), total

    def exists_external(
        self, pipeline_id: EntityId, provider: str, external_id: str
    ) -> bool:
        return (
            self._session.query(RepositoryModel)
            .filter(
                RepositoryModel.pipeline_id == str(pipeline_id),
                RepositoryModel.provider.ilike(provider.strip()),
                RepositoryModel.external_id.ilike(external_id.strip()),
            )
            .first()
            is not None
        )
