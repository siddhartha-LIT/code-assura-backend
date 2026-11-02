from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from app.auth.dependencies import require_pipeline_read
from app.auth.models import AuthenticatedPrincipal
from app.core.container import ApplicationContainer
from app.core.dependencies import get_container
from app.services.dora_metrics_service import DoraMetricsService

router = APIRouter(prefix="/dora", tags=["dora metrics"])


@router.get("/metrics")
def dora_metrics(
    project_id: UUID,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_pipeline_read)],
    environment: Literal["dev", "qa", "uat", "pre_prod", "prod"] = "dev",
    days: int = Query(default=30, ge=7, le=365),
):
    return DoraMetricsService(
        container.projects,
        container.project_delivery,
        container.releases,
        container.pipeline_runs,
        container.pipelines,
    ).metrics(
        principal.organization_id,
        project_id,
        environment,
        days,
    )
