from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.auth.dependencies import (
    get_authorized_pipeline,
    load_authorized_pipeline,
    require_pipeline_write,
)
from app.auth.models import AuthenticatedPrincipal
from app.core.dependencies import Container
from app.domain.pipelines.models import Pipeline
from app.domain.pipelines.triggers import (
    PipelineTrigger,
    WebhookContentType,
)
from app.domain.repositories.models import GitProvider
from app.schemas.ci_pipeline import (
    PipelineTriggerCreateRequest,
    PipelineTriggerCreateResponse,
    PipelineTriggerResponse,
    PipelineTriggerValidationResponse,
)

router = APIRouter(prefix="/ci-pipeline/triggers", tags=["ci-pipeline triggers"])
PipelineWriter = Annotated[
    AuthenticatedPrincipal, Depends(require_pipeline_write)
]
AuthorizedPipeline = Annotated[Pipeline, Depends(get_authorized_pipeline)]


def _response(trigger: PipelineTrigger) -> PipelineTriggerResponse:
    return PipelineTriggerResponse(
        id=trigger.id,
        pipeline_id=trigger.pipeline_id,
        repository_id=trigger.repository_id,
        trigger_type=trigger.trigger_type,
        branch=trigger.branch,
        webhook_name=trigger.webhook_name,
        webhook_url=trigger.webhook_url,
        secret_configured=trigger.encrypted_secret_token is not None,
        content_type=trigger.content_type,
        enabled=trigger.enabled,
        created_at=trigger.created_at,
    )


@router.get("/options")
def trigger_options(provider: GitProvider | None = None) -> dict[str, list[str]]:
    content_types = [WebhookContentType.JSON.value]
    if provider is None or provider is GitProvider.GITHUB:
        content_types.append(WebhookContentType.FORM_URL_ENCODED.value)
    return {
        "trigger_types": (
            ["manual"]
            if provider is GitProvider.BITBUCKET
            else ["manual", "push", "pull_request"]
        ),
        "content_types": content_types,
    }


@router.post("/create", response_model=PipelineTriggerCreateResponse, status_code=201)
def create_trigger(
    payload: PipelineTriggerCreateRequest,
    container: Container,
    principal: PipelineWriter,
) -> PipelineTriggerCreateResponse:
    load_authorized_pipeline(payload.pipeline_id, principal, container)
    trigger, webhook_url_validated = container.pipeline_triggers.create(
        pipeline_id=payload.pipeline_id,
        repository_id=payload.repository_id,
        trigger_type=payload.trigger_type,
        branch=payload.branch,
        webhook_name=payload.webhook_name,
        webhook_url=payload.webhook_url,
        secret_token=payload.secret_token,
        content_type=payload.content_type,
        enabled=payload.enabled,
    )
    response = _response(trigger)
    return PipelineTriggerCreateResponse(
        **response.model_dump(),
        validation=PipelineTriggerValidationResponse(
            repository_access_validated=True,
            branch_exists=True,
            webhook_url_format_validated=webhook_url_validated,
        ),
    )


@router.get("/{pipeline_id}", response_model=list[PipelineTriggerResponse])
def list_triggers(
    pipeline: AuthorizedPipeline,
    container: Container,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> list[PipelineTriggerResponse]:
    items, _ = container.pipeline_triggers.list(pipeline.id, offset, limit)
    return [_response(item) for item in items]
