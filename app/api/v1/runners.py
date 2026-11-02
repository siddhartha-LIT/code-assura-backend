from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, status

from app.auth.dependencies import require_pipeline_execute
from app.auth.models import AuthenticatedPrincipal
from app.core.container import ApplicationContainer
from app.core.dependencies import get_container
from app.schemas.runners import RunnerReadinessResponse, WorkerHeartbeatRequest

router = APIRouter(prefix="/runners", tags=["execution-runners"])


@router.get("/readiness", response_model=RunnerReadinessResponse)
def readiness(
    principal: Annotated[AuthenticatedPrincipal, Depends(require_pipeline_execute)],
    container: Annotated[ApplicationContainer, Depends(get_container)],
) -> RunnerReadinessResponse:
    return RunnerReadinessResponse.model_validate(
        container.runner_readiness.readiness(principal.organization_id),
        from_attributes=True,
    )


@router.post("/heartbeat", response_model=RunnerReadinessResponse)
def heartbeat(
    payload: WorkerHeartbeatRequest,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    authorization: Annotated[str | None, Header()] = None,
) -> RunnerReadinessResponse:
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.casefold() != "bearer" or not token:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Worker authentication required"
        )
    try:
        registration = container.runner_readiness.heartbeat(
            token=token,
            worker_id=payload.worker_id,
            capabilities=payload.capabilities,
            blockers=payload.blockers,
        )
    except PermissionError:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Worker authentication failed"
        ) from None
    result = container.runner_readiness.readiness(registration.organization_id)
    return RunnerReadinessResponse.model_validate(result, from_attributes=True)
