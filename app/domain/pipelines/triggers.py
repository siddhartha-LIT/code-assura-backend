from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID, uuid4

from app.domain.common.validation import require_text


class TriggerType(StrEnum):
    PUSH = "push"
    PULL_REQUEST = "pull_request"
    WEBHOOK = "webhook"
    MANUAL = "manual"
    SCHEDULE = "schedule"


class WebhookContentType(StrEnum):
    JSON = "application/json"
    FORM_URL_ENCODED = "application/x-www-form-urlencoded"


@dataclass(frozen=True, slots=True)
class PipelineTrigger:
    pipeline_id: UUID
    repository_id: UUID
    trigger_type: TriggerType
    branch: str
    webhook_name: str = ""
    webhook_url: str = ""
    encrypted_secret_token: str | None = None
    content_type: str = "application/json"
    enabled: bool = True
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    id: UUID = field(default_factory=uuid4)

    def __post_init__(self) -> None:
        require_text(self.branch, "branch")
        if self.trigger_type is TriggerType.WEBHOOK:
            require_text(self.webhook_name, "webhook name")
            require_text(self.webhook_url, "webhook URL")