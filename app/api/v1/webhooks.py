from typing import Annotated
from uuid import UUID

from fastapi import (
    APIRouter,
    BackgroundTasks,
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
    background_tasks: BackgroundTasks,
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
    background_tasks.add_task(
        container.github_webhooks.execute, accepted, container.pipeline_execution
    )
    return {"status": "accepted", "delivery_id": x_github_delivery}
