from app.application.credential_encryption import CredentialCipher
from app.application.errors import (
    ConflictError,
    EntityNotFoundError,
)
from app.application.ports import (
    PipelineRepositoryPort,
    RepositoryConnectionRepositoryPort,
    RepositoryCredentialRepositoryPort,
)
from app.application.repository_providers import RepositoryProviderValidator
from app.domain.common.errors import DomainValidationError
from app.domain.common.identifiers import EntityId
from app.domain.repositories.models import (
    GitProvider,
    Repository,
    RepositoryCredential,
)


class RepositoryIntegrationService:
    def __init__(
        self,
        pipelines: PipelineRepositoryPort,
        credentials: RepositoryCredentialRepositoryPort,
        repositories: RepositoryConnectionRepositoryPort,
        cipher: CredentialCipher,
        provider_validator: RepositoryProviderValidator,
    ) -> None:
        self._pipelines = pipelines
        self._credentials = credentials
        self._repositories = repositories
        self._cipher = cipher
        self._provider_validator = provider_validator

    def create_credential(
        self,
        pipeline_id: EntityId,
        provider: GitProvider,
        credential_name: str,
        username: str,
        pat_token: str,
        username_is_secret: bool,
        description: str,
    ) -> RepositoryCredential:
        if self._pipelines.get(pipeline_id) is None:
            raise EntityNotFoundError("pipeline", pipeline_id)
        stored_username = (
            self._cipher.encrypt(username) if username_is_secret else username
        )
        credential = RepositoryCredential(
            pipeline_id=pipeline_id,
            provider=provider,
            credential_name=credential_name,
            username_value=stored_username,
            encrypted_pat_token=self._cipher.encrypt(pat_token),
            username_is_secret=username_is_secret,
            description=description,
        )
        self._credentials.add(credential)
        return credential

    def list_credentials(
        self, pipeline_id: EntityId, offset: int, limit: int
    ) -> tuple[tuple[RepositoryCredential, ...], int]:
        if self._pipelines.get(pipeline_id) is None:
            raise EntityNotFoundError("pipeline", pipeline_id)
        return self._credentials.list_by_pipeline(pipeline_id, offset, limit)

    def create_repository(
        self,
        pipeline_id: EntityId,
        provider: GitProvider,
        credential_id: EntityId,
        repository_url: str,
    ) -> Repository:
        if self._pipelines.get(pipeline_id) is None:
            raise EntityNotFoundError("pipeline", pipeline_id)
        credential = self._credentials.get(credential_id)
        if credential is None or credential.pipeline_id != pipeline_id:
            raise EntityNotFoundError("repository credential", credential_id)
        if credential.provider is not provider:
            raise DomainValidationError(
                "repository provider does not match the selected credential provider"
            )

        username = (
            self._cipher.decrypt(credential.username_value)
            if credential.username_is_secret
            else credential.username_value
        )
        pat_token = self._cipher.decrypt(credential.encrypted_pat_token)
        try:
            remote = self._provider_validator.validate(
                provider, repository_url, username, pat_token
            )
        except ValueError as exc:
            raise DomainValidationError(str(exc)) from exc

        if self._repositories.exists_external(
            pipeline_id, provider.value, remote.external_id
        ):
            raise ConflictError("repository is already connected to this pipeline")

        repository = Repository(
            pipeline_id=pipeline_id,
            provider=provider.value,
            external_id=remote.external_id,
            full_name=remote.full_name,
            default_branch=remote.default_branch,
            repository_url=repository_url,
            credential_id=credential.id,
            description=remote.description,
        )
        self._repositories.add(repository)
        return repository
