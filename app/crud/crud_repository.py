from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError
from app.domain.repositories.models import Repository, RepositoryCredential
from app.models import (
    RepositoryCredentialModel,
    RepositoryModel,
)


def _credential(row: RepositoryCredentialModel) -> RepositoryCredential:
    return RepositoryCredential(
        id=row.id,
        pipeline_id=row.pipeline_id,
        provider=row.provider,
        credential_name=row.credential_name,
        username_value=row.username_value,
        username_is_secret=row.username_is_secret,
        encrypted_pat_token=row.encrypted_pat_token,
        description=row.description,
        created_at=row.created_at,
    )


def _repository(row: RepositoryModel) -> Repository:
    return Repository(
        id=row.id,
        pipeline_id=row.pipeline_id,
        provider=row.provider,
        external_id=row.external_id,
        full_name=row.full_name,
        default_branch=row.default_branch,
        repository_url=row.repository_url,
        credential_id=row.credential_id,
        description=row.description,
        created_at=row.created_at,
    )


def _page(session: Session, model, pipeline_id: UUID, offset: int, limit: int):
    # Count and page come from the (pipeline_id, created_at) index.
    where = model.pipeline_id == pipeline_id
    total = session.scalar(select(func.count()).select_from(model).where(where))
    rows = session.scalars(
        select(model)
        .where(where)
        .order_by(model.created_at, model.id)
        .offset(offset)
        .limit(limit)
    ).all()
    return rows, total or 0


class SqlCredentialStore:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, credential: RepositoryCredential) -> None:
        self._session.add(
            RepositoryCredentialModel(
                id=credential.id,
                pipeline_id=credential.pipeline_id,
                provider=credential.provider,
                credential_name=credential.credential_name,
                username_value=credential.username_value,
                username_is_secret=credential.username_is_secret,
                encrypted_pat_token=credential.encrypted_pat_token,
                description=credential.description,
                created_at=credential.created_at,
            )
        )
        try:
            self._session.commit()
        except IntegrityError as exc:
            self._session.rollback()
            raise ConflictError(
                f"repository credential id already exists: {credential.id}"
            ) from exc

    def get(self, credential_id: UUID) -> RepositoryCredential | None:
        row = self._session.get(RepositoryCredentialModel, credential_id)
        return _credential(row) if row else None

    def list_by_pipeline(
        self, pipeline_id: UUID, offset: int, limit: int
    ) -> tuple[tuple[RepositoryCredential, ...], int]:
        rows, total = _page(
            self._session, RepositoryCredentialModel, pipeline_id, offset, limit
        )
        return tuple(_credential(row) for row in rows), total


class SqlRepositoryStore:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, repository: Repository) -> None:
        self._session.add(
            RepositoryModel(
                id=repository.id,
                pipeline_id=repository.pipeline_id,
                provider=repository.provider,
                external_id=repository.external_id,
                full_name=repository.full_name,
                default_branch=repository.default_branch,
                repository_url=repository.repository_url,
                credential_id=repository.credential_id,
                description=repository.description,
                created_at=repository.created_at,
            )
        )
        try:
            self._session.commit()
        except IntegrityError as exc:
            self._session.rollback()
            raise ConflictError(
                "repository is already connected to this pipeline"
            ) from exc

    def get(self, repository_id: UUID) -> Repository | None:
        row = self._session.get(RepositoryModel, repository_id)
        return _repository(row) if row else None

    def list_by_pipeline(
        self, pipeline_id: UUID, offset: int, limit: int
    ) -> tuple[tuple[Repository, ...], int]:
        rows, total = _page(self._session, RepositoryModel, pipeline_id, offset, limit)
        return tuple(_repository(row) for row in rows), total
