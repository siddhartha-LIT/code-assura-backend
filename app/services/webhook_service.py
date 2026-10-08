import hashlib
import hmac
import json
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import parse_qs

from app.core.security import CredentialCipher
from app.domain.common.errors import DomainValidationError
from app.domain.common.identifiers import EntityId
from app.domain.pipelines.triggers import PipelineTrigger, TriggerType
from app.services.local_pipeline_service import LocalPipelineRunService
from app.services.ports import (
    CommitMetadata,
    PipelineTriggerRepositoryPort,
    RepositoryStorePort,
)


@dataclass(frozen=True, slots=True)
class AcceptedWebhook:
    delivery_id: str
    event: str
    trigger: PipelineTrigger
    branch: str
    commit_sha: str
    actor: str
    commit: CommitMetadata | None
    pull_request_number: int | None


class GitHubWebhookService:
    """Verifies and normalizes GitHub delivery before the shared run engine."""

    def __init__(
        self,
        triggers: PipelineTriggerRepositoryPort,
        repositories: RepositoryStorePort,
        cipher: CredentialCipher,
        local_runs: LocalPipelineRunService,
    ) -> None:
        self._triggers = triggers
        self._repositories = repositories
        self._cipher = cipher
        self._local_runs = local_runs

    def accept(
        self,
        pipeline_id: EntityId,
        event: str,
        delivery_id: str,
        signature: str,
        body: bytes,
        content_type: str = "application/json",
    ) -> AcceptedWebhook | None:
        if not delivery_id:
            raise DomainValidationError("X-GitHub-Delivery is required")
        if event not in {"push", "pull_request"}:
            raise DomainValidationError(
                "only GitHub push and pull_request events are supported"
            )
        if len(body) > 2_000_000:
            raise DomainValidationError("GitHub webhook body exceeds 2 MB")
        try:
            if (
                content_type.split(";", 1)[0].strip()
                == "application/x-www-form-urlencoded"
            ):
                form = parse_qs(body.decode("utf-8"), strict_parsing=True)
                payload = json.loads(form["payload"][0])
            else:
                payload = json.loads(body)
        except (KeyError, ValueError, UnicodeDecodeError) as exc:
            raise DomainValidationError(
                "GitHub webhook body must be valid JSON"
            ) from exc
        if event == "push":
            branch = str(payload.get("ref", "")).removeprefix("refs/heads/")
            commit_sha = str(payload.get("after") or "")
            trigger_type = TriggerType.PUSH
            head = payload.get("head_commit") or {}
            author = head.get("author") or {}
            raw_timestamp = head.get("timestamp")
            commit = CommitMetadata(
                author=str(author.get("name") or ""),
                message=str(head.get("message") or ""),
                timestamp=(
                    datetime.fromisoformat(raw_timestamp.replace("Z", "+00:00"))
                    if raw_timestamp
                    else None
                ),
            )
            pull_request_number = None
        else:
            pull_request = payload.get("pull_request") or {}
            branch = str((pull_request.get("base") or {}).get("ref") or "")
            commit_sha = str((pull_request.get("head") or {}).get("sha") or "")
            trigger_type = TriggerType.PULL_REQUEST
            commit = None
            pull_request_number = payload.get("number")
        actor = str((payload.get("sender") or {}).get("login") or "github")
        external_repository_id = str(
            (payload.get("repository") or {}).get("id") or ""
        )
        triggers, _ = self._triggers.list_by_pipeline(pipeline_id, 0, 100)
        candidates = [
            item
            for item in triggers
            if item.enabled
            and item.trigger_type is trigger_type
            and item.branch == branch
            and item.encrypted_secret_token is not None
            and item.content_type == content_type.split(";", 1)[0].strip()
            and (repository := self._repositories.get(item.repository_id))
            is not None
            and repository.external_id == external_repository_id
        ]
        if len(candidates) != 1:
            raise DomainValidationError(
                "exactly one enabled trigger must match this event and target branch"
            )
        trigger = candidates[0]
        secret = self._cipher.decrypt(trigger.encrypted_secret_token or "")
        digest = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        expected = "sha256=" + digest
        if not signature or not hmac.compare_digest(signature, expected):
            raise PermissionError("GitHub webhook signature is invalid")
        if not branch or not commit_sha:
            raise DomainValidationError(
                "GitHub event did not contain a branch and exact commit SHA"
            )
        if not self._triggers.claim_delivery(pipeline_id, f"{delivery_id}:{event}"):
            return None
        return AcceptedWebhook(
            delivery_id,
            event,
            trigger,
            branch,
            commit_sha,
            actor,
            commit,
            int(pull_request_number) if pull_request_number is not None else None,
        )

    async def execute(self, accepted: AcceptedWebhook, execution) -> None:
        run = self._local_runs.prepare_at_commit(
            accepted.trigger.pipeline_id,
            accepted.trigger.repository_id,
            accepted.branch,
            accepted.commit_sha,
            trigger_type=accepted.trigger.trigger_type.value.upper(),
            triggered_by=accepted.actor,
            commit=accepted.commit,
            pull_request_number=accepted.pull_request_number,
        )
        await execution.execute(run.id)
