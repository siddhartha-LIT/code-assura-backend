from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.auth.dependencies import (
    get_authorized_pipeline,
    load_authorized_pipeline,
    require_pipeline_write,
)
from app.auth.models import AuthenticatedPrincipal
from app.core.container import ApplicationContainer
from app.core.dependencies import get_container
from app.domain.pipelines.models import Pipeline
from app.schemas.ci_pipeline import (
    PipelineComponentCreateRequest,
    PipelineComponentResponse,
)

router = APIRouter(prefix="/ci-pipeline/component", tags=["ci-pipeline components"])
Container = Annotated[ApplicationContainer, Depends(get_container)]
PipelineWriter = Annotated[
    AuthenticatedPrincipal, Depends(require_pipeline_write)
]
AuthorizedPipeline = Annotated[Pipeline, Depends(get_authorized_pipeline)]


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
    principal: PipelineWriter,
) -> PipelineComponentResponse:
    load_authorized_pipeline(payload.pipeline_id, principal, container)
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
    pipeline: AuthorizedPipeline,
    container: Container,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> list[PipelineComponentResponse]:
    items, _ = container.pipeline_components.list(pipeline.id, offset, limit)
    return list(items)
