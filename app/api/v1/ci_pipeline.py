from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status

from app.core.container import ApplicationContainer
from app.core.dependencies import get_container
from app.schemas.ci_pipeline import (
    PipelineComponentCreateRequest,
    PipelineComponentResponse,
)

router = APIRouter(prefix="/ci-pipeline/component", tags=["ci-pipeline components"])
Container = Annotated[ApplicationContainer, Depends(get_container)]


@router.get("/options")
def component_options(container: Container) -> dict[str, object]:
    return container.pipeline_components.options()


@router.post(
    "/create",
    response_model=PipelineComponentResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_component(
    payload: PipelineComponentCreateRequest,
    container: Container,
) -> PipelineComponentResponse:
    return container.pipeline_components.create(
        pipeline_id=payload.pipeline_id,
        component=payload.component,
        language=payload.language,
        framework=payload.framework,
        artifact_type=payload.artifact_type,
        database=payload.database,
        migration_tool=payload.migration_tool,
        language_version=payload.language_version,
        dockerfile_directory=payload.dockerfile_directory,
    )


@router.get("/{pipeline_id}", response_model=list[PipelineComponentResponse])
def list_components(
    pipeline_id: UUID,
    container: Container,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> list[PipelineComponentResponse]:
    items, _ = container.pipeline_components.list(pipeline_id, offset, limit)
    return list(items)
