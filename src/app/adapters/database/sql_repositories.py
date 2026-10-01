"""SQL-backed repository adapter for the Repositories (source-code connections) module."""

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.adapters.database.repositories import (
    RepositoryCredentialModel,
    RepositoryModel,
)
from app.application.errors import ConflictError
from app.domain.common.identifiers import EntityId
from app.domain.repositories.models import GitProvider, Repository, RepositoryCredential


def _to_domain(row: RepositoryModel) -> Repository:
    return Repository(
        id=EntityId(row.id),
        pipeline_id=EntityId(row.pipeline_id),
        provider=row.provider.value,
        external_id=row.external_id,
        full_name=row.full_name,
        default_branch=row.default_branch,
        repository_url=row.repository_url,
        credential_id=row.credential_id,
        description=row.description,
        created_at=row.created_at,
    )


def _to_row(repo: Repository) -> RepositoryModel:
    return RepositoryModel(
        id=str(repo.id),
        pipeline_id=str(repo.pipeline_id),
        provider=GitProvider(repo.provider),
        external_id=repo.external_id,
        full_name=repo.full_name,
        default_branch=repo.default_branch,
        repository_url=repo.repository_url,
        credential_id=repo.credential_id,
        description=repo.description,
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


class SqlRepositoryCredentialRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, credential: RepositoryCredential) -> None:
        self._session.add(
            RepositoryCredentialModel(
                id=credential.id,
                pipeline_id=str(credential.pipeline_id),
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

    def get(self, credential_id: EntityId) -> RepositoryCredential | None:
        row = self._session.get(RepositoryCredentialModel, credential_id)
        if row is None:
            return None
        return RepositoryCredential(
            pipeline_id=EntityId(row.pipeline_id),
            provider=row.provider,
            credential_name=row.credential_name,
            username_value=row.username_value,
            username_is_secret=row.username_is_secret,
            encrypted_pat_token=row.encrypted_pat_token,
            description=row.description,
            created_at=row.created_at,
            id=row.id,
        )

    def list_by_pipeline(
        self, pipeline_id: EntityId, offset: int, limit: int
    ) -> tuple[tuple[RepositoryCredential, ...], int]:
        query = self._session.query(RepositoryCredentialModel).filter(
            RepositoryCredentialModel.pipeline_id == str(pipeline_id)
        )
        total = query.count()
        rows = (
            query.order_by(RepositoryCredentialModel.created_at)
            .offset(offset)
            .limit(limit)
            .all()
        )
        return tuple(
            RepositoryCredential(
                pipeline_id=EntityId(row.pipeline_id),
                provider=row.provider,
                credential_name=row.credential_name,
                username_value=row.username_value,
                username_is_secret=row.username_is_secret,
                encrypted_pat_token=row.encrypted_pat_token,
                description=row.description,
                created_at=row.created_at,
                id=row.id,
            )
            for row in rows
        ), total
