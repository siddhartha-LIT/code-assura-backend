from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status

from app.api.dependencies import get_container
from app.api.mappers import (
    pipeline_config,
    pipeline_detail,
    pipeline_summary,
    resolved_definition,
)
from app.api.schemas.common import PageResponse
from app.api.schemas.pipelines import (
    PipelineConfigVersionCreateRequest,
    PipelineConfigVersionResponse,
    PipelineCreateRequest,
    PipelineDetailResponse,
    PipelineSummaryResponse,
    ResolvedPipelineDefinitionResponse,
)
from app.application.container import ApplicationContainer


router = APIRouter(tags=["pipelines"])
Container = Annotated[ApplicationContainer, Depends(get_container)]


@router.post(
    "/repositories/{repository_id}/pipelines",
    response_model=PipelineDetailResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_pipeline(
    repository_id: UUID,
    payload: PipelineCreateRequest,
    container: Container,
) -> PipelineDetailResponse:
    return pipeline_detail(
        container.pipelines.create(
            repository_id=repository_id,
            name=payload.name,
            description=payload.description,
        )
    )


@router.get(
    "/repositories/{repository_id}/pipelines",
    response_model=PageResponse[PipelineSummaryResponse],
)
def list_pipelines(
    repository_id: UUID,
    container: Container,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> PageResponse[PipelineSummaryResponse]:
    items, total = container.pipelines.list(repository_id, offset, limit)
    return PageResponse(
        items=[pipeline_summary(item) for item in items],
        offset=offset,
        limit=limit,
        total=total,
    )


@router.get("/pipelines/{pipeline_id}", response_model=PipelineDetailResponse)
def get_pipeline(pipeline_id: UUID, container: Container) -> PipelineDetailResponse:
    return pipeline_detail(container.pipelines.get(pipeline_id))


@router.post(
    "/pipelines/{pipeline_id}/config-versions",
    response_model=PipelineConfigVersionResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_config_version(
    pipeline_id: UUID,
    payload: PipelineConfigVersionCreateRequest,
    container: Container,
) -> PipelineConfigVersionResponse:
    return pipeline_config(
        container.pipeline_configs.publish(
            pipeline_id=pipeline_id,
            definition_mode=payload.definition_mode,
            configuration=payload.configuration,
            schema_version=payload.schema_version,
        )
    )


@router.get(
    "/pipelines/{pipeline_id}/config-versions",
    response_model=PageResponse[PipelineConfigVersionResponse],
)
def list_config_versions(
    pipeline_id: UUID,
    container: Container,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> PageResponse[PipelineConfigVersionResponse]:
    items, total = container.pipeline_configs.list(pipeline_id, offset, limit)
    return PageResponse(
        items=[pipeline_config(item) for item in items],
        offset=offset,
        limit=limit,
        total=total,
    )


@router.get(
    "/pipeline-config-versions/{config_version_id}",
    response_model=PipelineConfigVersionResponse,
)
def get_config_version(
    config_version_id: UUID, container: Container
) -> PipelineConfigVersionResponse:
    return pipeline_config(container.pipeline_configs.get(config_version_id))


@router.get(
    "/pipeline-config-versions/{config_version_id}/resolved-definition",
    response_model=ResolvedPipelineDefinitionResponse,
)
def get_resolved_definition(
    config_version_id: UUID, container: Container
) -> ResolvedPipelineDefinitionResponse:
    # Clients may inspect backend-derived topology but cannot author or mutate it.
    return resolved_definition(
        container.pipeline_configs.get_resolved_definition(config_version_id)
    )
