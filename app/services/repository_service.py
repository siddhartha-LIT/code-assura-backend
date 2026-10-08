from dataclasses import dataclass
from uuid import UUID

from app.core.exceptions import EntityNotFoundError
from app.core.security import CredentialCipher
from app.domain.common.errors import DomainValidationError
from app.domain.repositories.models import (
    GitProvider,
    Repository,
    RepositoryCredential,
)
from app.services.ports import (
    CommitMetadata,
    CredentialStorePort,
    GitProviderPort,
    PipelineDirectoryPort,
    PipelineRepositoryPort,
    RepositoryStorePort,
)


class PipelineDirectory:
    """Answers whether a pipeline exists, straight from the pipeline store."""

    def __init__(self, pipelines: PipelineRepositoryPort) -> None:
        self._pipelines = pipelines

    def exists(self, pipeline_id: UUID) -> bool:
        return self._pipelines.get(pipeline_id) is not None


@dataclass(frozen=True, slots=True)
class RepositoryAccess:
    repository: Repository
    username: str
    pat_token: str


class RepositoryIntegrationService:
    def __init__(
        self,
        pipelines: PipelineDirectoryPort,
        credentials: CredentialStorePort,
        repositories: RepositoryStorePort,
        cipher: CredentialCipher,
        provider: GitProviderPort,
    ) -> None:
        self._pipelines = pipelines
        self._credentials = credentials
        self._repositories = repositories
        self._cipher = cipher
        self._provider = provider

    def create_credential(
        self,
        pipeline_id: UUID,
        provider: GitProvider,
        credential_name: str,
        username: str,
        pat_token: str,
        username_is_secret: bool,
        description: str,
    ) -> RepositoryCredential:
        self._require_pipeline(pipeline_id)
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
        self, pipeline_id: UUID, offset: int, limit: int
    ) -> tuple[tuple[RepositoryCredential, ...], int]:
        self._require_pipeline(pipeline_id)
        return self._credentials.list_by_pipeline(pipeline_id, offset, limit)

    def create_repository(
        self,
        pipeline_id: UUID,
        provider: GitProvider,
        credential_id: UUID,
        repository_url: str,
    ) -> Repository:
        self._require_pipeline(pipeline_id)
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
            remote = self._provider.validate(
                provider, repository_url, username, pat_token
            )
        except ValueError as exc:
            raise DomainValidationError(str(exc)) from exc

        # Duplicate connections are rejected by the store's unique constraint,
        # which also holds under concurrent requests.
        repository = Repository(
            pipeline_id=pipeline_id,
            provider=provider,
            external_id=remote.external_id,
            full_name=remote.full_name,
            default_branch=remote.default_branch,
            repository_url=repository_url,
            credential_id=credential.id,
            description=remote.description,
        )
        self._repositories.add(repository)
        return repository

    def list_repositories(
        self, pipeline_id: UUID, offset: int, limit: int
    ) -> tuple[tuple[Repository, ...], int]:
        self._require_pipeline(pipeline_id)
        return self._repositories.list_by_pipeline(pipeline_id, offset, limit)

    def get_repository(self, repository_id: UUID) -> Repository:
        repository = self._repositories.get(repository_id)
        if repository is None:
            raise EntityNotFoundError("repository", repository_id)
        return repository

    def list_branches(self, repository_id: UUID) -> tuple[str, ...]:
        repository = self.get_repository(repository_id)
        credential = self._credentials.get(repository.credential_id)
        if credential is None:
            raise EntityNotFoundError("repository credential", repository.credential_id)
        username = (
            self._cipher.decrypt(credential.username_value)
            if credential.username_is_secret
            else credential.username_value
        )
        pat_token = self._cipher.decrypt(credential.encrypted_pat_token)
        try:
            return self._provider.list_branches(repository, username, pat_token)
        except ValueError as exc:
            raise DomainValidationError(str(exc)) from exc

    def validate_branch(self, repository_id: UUID, branch: str) -> None:
        branches = self.list_branches(repository_id)
        if branch not in branches:
            raise DomainValidationError(
                f"Branch '{branch}' does not exist in the connected repository"
            )

    def resolve_branch(self, repository_id: UUID, branch: str) -> str:
        access = self.checkout_access(repository_id)
        try:
            return self._provider.resolve_branch(
                access.repository, branch, access.username, access.pat_token
            )
        except ValueError as exc:
            raise DomainValidationError(str(exc)) from exc

    def read_file(self, repository_id: UUID, path: str, commit_sha: str) -> str:
        access = self.checkout_access(repository_id)
        try:
            return self._provider.read_file(
                access.repository,
                path,
                commit_sha,
                access.username,
                access.pat_token,
            )
        except ValueError as exc:
            raise DomainValidationError(str(exc)) from exc

    def commit_metadata(self, repository_id: UUID, commit_sha: str) -> CommitMetadata:
        access = self.checkout_access(repository_id)
        provider_method = getattr(self._provider, "commit_metadata", None)
        if provider_method is None:
            return CommitMetadata(author="", message="", timestamp=None)
        try:
            return provider_method(
                access.repository, commit_sha, access.username, access.pat_token
            )
        except ValueError as exc:
            raise DomainValidationError(str(exc)) from exc

    def checkout_access(self, repository_id: UUID) -> RepositoryAccess:
        repository = self.get_repository(repository_id)
        credential = self._credentials.get(repository.credential_id)
        if credential is None:
            raise EntityNotFoundError("repository credential", repository.credential_id)
        username = (
            self._cipher.decrypt(credential.username_value)
            if credential.username_is_secret
            else credential.username_value
        )
        return RepositoryAccess(
            repository=repository,
            username=username,
            pat_token=self._cipher.decrypt(credential.encrypted_pat_token),
        )

    def _require_pipeline(self, pipeline_id: UUID) -> None:
        if not self._pipelines.exists(pipeline_id):
            raise EntityNotFoundError("pipeline", pipeline_id)
