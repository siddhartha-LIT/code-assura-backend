from typing import Annotated
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
    Request,
    status,
)

from app.core.container import ApplicationContainer
from app.core.dependencies import get_container

router = APIRouter(prefix="/webhooks/github", tags=["github-webhooks"])
Container = Annotated[ApplicationContainer, Depends(get_container)]


@router.post("/{pipeline_id}", status_code=status.HTTP_202_ACCEPTED)
async def github_webhook(
    pipeline_id: UUID,
    request: Request,
    container: Container,
    x_github_event: Annotated[str, Header(alias="X-GitHub-Event")],
    x_github_delivery: Annotated[str, Header(alias="X-GitHub-Delivery")],
    x_hub_signature_256: Annotated[str, Header(alias="X-Hub-Signature-256")],
    content_type: Annotated[str, Header(alias="Content-Type")] = "application/json",
) -> dict[str, str]:
    body = await request.body()
    try:
        accepted = container.github_webhooks.accept(
            pipeline_id,
            x_github_event,
            x_github_delivery,
            x_hub_signature_256,
            body,
            content_type,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    if accepted is None:
        return {"status": "duplicate", "delivery_id": x_github_delivery}
    run = container.github_webhooks.prepare(accepted)
    pipeline = container.pipelines.get(run.pipeline_id)
    project = container.projects.get(pipeline.project_id)
    if project.organization_id is None:
        raise HTTPException(
            status_code=409, detail="Pipeline project has no organization ownership"
        )
    container.execution_queue.enqueue(project.organization_id, run.id)
    return {"status": "accepted", "delivery_id": x_github_delivery}
