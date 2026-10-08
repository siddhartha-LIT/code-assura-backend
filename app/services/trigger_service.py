from urllib.parse import urlsplit
from uuid import UUID

from app.core.exceptions import EntityNotFoundError
from app.core.security import CredentialCipher
from app.domain.common.errors import DomainValidationError
from app.domain.pipelines.triggers import (
    PipelineTrigger,
    TriggerType,
    WebhookContentType,
)
from app.domain.repositories.models import GitProvider
from app.services.ports import (
    PipelineDirectoryPort,
    PipelineTriggerRepositoryPort,
    RepositoryBranchValidatorPort,
    RepositoryStorePort,
)


class PipelineTriggerService:
    def __init__(
        self,
        pipelines: PipelineDirectoryPort,
        repositories: RepositoryStorePort,
        triggers: PipelineTriggerRepositoryPort,
        branch_validator: RepositoryBranchValidatorPort,
        cipher: CredentialCipher,
    ) -> None:
        self._pipelines = pipelines
        self._repositories = repositories
        self._triggers = triggers
        self._branch_validator = branch_validator
        self._cipher = cipher

    def create(
        self,
        pipeline_id: UUID,
        repository_id: UUID,
        trigger_type: TriggerType,
        branch: str,
        webhook_name: str,
        webhook_url: str,
        secret_token: str | None,
        content_type: str,
        enabled: bool,
    ) -> tuple[PipelineTrigger, bool | None]:
        if not self._pipelines.exists(pipeline_id):
            raise EntityNotFoundError("pipeline", pipeline_id)
        repository = self._repositories.get(repository_id)
        if repository is None or repository.pipeline_id != pipeline_id:
            raise EntityNotFoundError("repository", repository_id)
        self._branch_validator.validate_branch(repository_id, branch)
        if (
            trigger_type in {TriggerType.PUSH, TriggerType.PULL_REQUEST}
            and repository.provider is not GitProvider.GITHUB
        ):
            raise DomainValidationError(
                "push and pull-request webhook delivery is currently supported "
                "for GitHub"
            )
        if (
            trigger_type is TriggerType.WEBHOOK
            and content_type == WebhookContentType.FORM_URL_ENCODED
            and repository.provider is not GitProvider.GITHUB
        ):
            raise DomainValidationError(
                "application/x-www-form-urlencoded is only supported for "
                "GitHub webhooks"
            )
        webhook_url_validated = (
            self._validate_webhook_url(webhook_url)
            if trigger_type is TriggerType.WEBHOOK
            else None
        )
        if (
            trigger_type in {TriggerType.PUSH, TriggerType.PULL_REQUEST}
            and not secret_token
        ):
            raise DomainValidationError(
                "GitHub push and pull-request triggers require a webhook secret"
            )
        trigger = PipelineTrigger(
            pipeline_id=pipeline_id,
            repository_id=repository_id,
            trigger_type=trigger_type,
            branch=branch,
            webhook_name=webhook_name,
            webhook_url=webhook_url,
            encrypted_secret_token=(
                self._cipher.encrypt(secret_token) if secret_token else None
            ),
            content_type=content_type,
            enabled=enabled,
        )
        self._triggers.add(trigger)
        return trigger, webhook_url_validated

    @staticmethod
    def _validate_webhook_url(webhook_url: str) -> bool:
        try:
            parsed = urlsplit(webhook_url)
            valid = (
                parsed.scheme == "https"
                and bool(parsed.hostname)
                and parsed.username is None
                and parsed.password is None
                and not parsed.query
                and not parsed.fragment
            )
            port = parsed.port
            if port is not None and not 1 <= port <= 65535:
                valid = False
        except ValueError:
            valid = False
        if not valid:
            raise DomainValidationError(
                "Webhook URL must be a valid HTTPS URL without credentials "
                "or a fragment"
            )
        return True

    def list(
        self, pipeline_id: UUID, offset: int, limit: int
    ) -> tuple[tuple[PipelineTrigger, ...], int]:
        if not self._pipelines.exists(pipeline_id):
            raise EntityNotFoundError("pipeline", pipeline_id)
        return self._triggers.list_by_pipeline(pipeline_id, offset, limit)
