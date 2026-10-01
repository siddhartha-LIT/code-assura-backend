from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from repository_integration_service.models import (
    ConnectedRepository,
    GitProvider,
    RepositoryCredential,
)
from repository_integration_service.providers import (
    InvalidRepositoryAccess,
    ProviderClient,
    ProviderRepository,
)
from repository_integration_service.security import CredentialCipher


class ResourceNotFound(LookupError):
    pass


class ResourceConflict(ValueError):
    pass


class IntegrationService:
    def __init__(
        self, session: Session, cipher: CredentialCipher, providers: ProviderClient
    ) -> None:
        self._session = session
        self._cipher = cipher
        self._providers = providers

    def create_credential(
        self,
        *,
        credential_id: str,
        scope_id: UUID,
        provider: GitProvider,
        username: str,
        pat_token: str,
        username_is_secret: bool,
        description: str,
    ) -> RepositoryCredential:
        if self._session.get(RepositoryCredential, credential_id) is not None:
            raise ResourceConflict("Credential ID is already in use")
        stored_username = (
            self._cipher.encrypt(username) if username_is_secret else username
        )
        item = RepositoryCredential(
            id=credential_id,
            scope_id=scope_id,
            provider=provider,
            username_value=stored_username,
            username_is_secret=username_is_secret,
            encrypted_pat_token=self._cipher.encrypt(pat_token),
            description=description,
        )
        self._session.add(item)
        try:
            self._session.commit()
        except IntegrityError as exc:
            self._session.rollback()
            raise ResourceConflict("Credential ID is already in use") from exc
        self._session.refresh(item)
        return item

    def list_credentials(
        self, scope_id: UUID, offset: int, limit: int
    ) -> tuple[list[RepositoryCredential], int]:
        query = select(RepositoryCredential).where(
            RepositoryCredential.scope_id == scope_id
        )
        total = (
            self._session.scalar(select(func.count()).select_from(query.subquery()))
            or 0
        )
        rows = self._session.scalars(
            query.order_by(RepositoryCredential.created_at).offset(offset).limit(limit)
        ).all()
        return list(rows), total

    def create_repository(
        self,
        *,
        scope_id: UUID,
        provider: GitProvider,
        credential_id: str,
        repository_url: str,
    ) -> ConnectedRepository:
        credential = self._session.get(RepositoryCredential, credential_id)
        if credential is None or credential.scope_id != scope_id:
            raise ResourceNotFound("Repository credential not found in this scope")
        if credential.provider is not provider:
            raise InvalidRepositoryAccess(
                "Provider does not match the referenced credential"
            )
        username = (
            self._cipher.decrypt(credential.username_value)
            if credential.username_is_secret
            else credential.username_value
        )
        token = self._cipher.decrypt(credential.encrypted_pat_token)
        remote: ProviderRepository = self._providers.validate(
            provider, repository_url, username, token
        )
        existing = self._session.scalar(
            select(ConnectedRepository).where(
                ConnectedRepository.scope_id == scope_id,
                ConnectedRepository.provider == provider,
                ConnectedRepository.external_id == remote.external_id,
            )
        )
        if existing is not None:
            raise ResourceConflict("Repository is already connected in this scope")
        item = ConnectedRepository(
            scope_id=scope_id,
            credential_id=credential.id,
            provider=provider,
            external_id=remote.external_id,
            full_name=remote.full_name,
            default_branch=remote.default_branch,
            repository_url=repository_url,
            description=remote.description,
        )
        self._session.add(item)
        try:
            self._session.commit()
        except IntegrityError as exc:
            self._session.rollback()
            raise ResourceConflict(
                "Repository is already connected in this scope"
            ) from exc
        self._session.refresh(item)
        return item

    def list_repositories(
        self, scope_id: UUID, offset: int, limit: int
    ) -> tuple[list[ConnectedRepository], int]:
        query = select(ConnectedRepository).where(
            ConnectedRepository.scope_id == scope_id
        )
        total = (
            self._session.scalar(select(func.count()).select_from(query.subquery()))
            or 0
        )
        rows = self._session.scalars(
            query.order_by(ConnectedRepository.created_at).offset(offset).limit(limit)
        ).all()
        return list(rows), total
