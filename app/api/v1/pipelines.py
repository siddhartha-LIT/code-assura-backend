from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.auth.dependencies import (
    get_authorized_config_version,
    get_authorized_pipeline,
    get_authorized_pipeline_write,
    get_authorized_project,
    get_authorized_project_write,
)
from app.core.container import ApplicationContainer
from app.core.dependencies import get_container
from app.domain.pipelines.models import (
    Pipeline,
    PipelineConfigVersion,
    PipelineRetentionPolicy,
)
from app.domain.projects.models import Project
from app.schemas.common import PageResponse
from app.schemas.mappers import (
    pipeline_config,
    pipeline_detail,
    pipeline_summary,
    resolved_definition,
)
from app.schemas.pipelines import (
    PipelineConfigVersionCreateRequest,
    PipelineConfigVersionResponse,
    PipelineCreateRequest,
    PipelineDetailResponse,
    PipelineRetentionPolicyUpdateRequest,
    PipelineSummaryResponse,
    ResolvedPipelineDefinitionResponse,
)

router = APIRouter(tags=["pipelines"])
Container = Annotated[ApplicationContainer, Depends(get_container)]
AuthorizedProject = Annotated[Project, Depends(get_authorized_project)]
AuthorizedProjectWrite = Annotated[Project, Depends(get_authorized_project_write)]
AuthorizedPipeline = Annotated[Pipeline, Depends(get_authorized_pipeline)]
AuthorizedPipelineWrite = Annotated[
    Pipeline, Depends(get_authorized_pipeline_write)
]
AuthorizedConfig = Annotated[
    PipelineConfigVersion, Depends(get_authorized_config_version)
]


@router.post(
    "/projects/{project_id}/pipelines",
    response_model=PipelineDetailResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_pipeline(
    project: AuthorizedProjectWrite,
    payload: PipelineCreateRequest,
    container: Container,
) -> PipelineDetailResponse:
    return pipeline_detail(
        container.pipelines.create(
            project_id=project.id,
            name=payload.name,
            description=payload.description,
        )
    )


@router.get(
    "/projects/{project_id}/pipelines",
    response_model=PageResponse[PipelineSummaryResponse],
)
def list_pipelines(
    project: AuthorizedProject,
    container: Container,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> PageResponse[PipelineSummaryResponse]:
    items, total = container.pipelines.list(project.id, offset, limit)
    return PageResponse(
        items=[pipeline_summary(item) for item in items],
        offset=offset,
        limit=limit,
        total=total,
    )


@router.get("/pipelines/{pipeline_id}", response_model=PipelineDetailResponse)
def get_pipeline(pipeline: AuthorizedPipeline) -> PipelineDetailResponse:
    return pipeline_detail(pipeline)


@router.delete(
    "/pipelines/{pipeline_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_pipeline(
    pipeline: AuthorizedPipelineWrite,
    container: Container,
) -> None:
    container.pipelines.delete(pipeline.id)


@router.put(
    "/pipelines/{pipeline_id}/retention-policy",
    response_model=PipelineDetailResponse,
)
def update_pipeline_retention(
    pipeline: AuthorizedPipelineWrite,
    payload: PipelineRetentionPolicyUpdateRequest,
    container: Container,
) -> PipelineDetailResponse:
    updated = container.pipelines.update_retention(
        pipeline.id,
        PipelineRetentionPolicy(
            enabled=payload.enabled,
            keep_days=payload.keep_days,
            keep_last_runs=payload.keep_last_runs,
            log_retention_days=payload.log_retention_days,
            artifact_retention_days=payload.artifact_retention_days,
        ),
    )
    return pipeline_detail(updated)


@router.post(
    "/pipelines/{pipeline_id}/config-versions",
    response_model=PipelineConfigVersionResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_config_version(
    pipeline: AuthorizedPipelineWrite,
    payload: PipelineConfigVersionCreateRequest,
    container: Container,
) -> PipelineConfigVersionResponse:
    return pipeline_config(
        container.pipeline_configs.publish(
            pipeline_id=pipeline.id,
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
    pipeline: AuthorizedPipeline,
    container: Container,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> PageResponse[PipelineConfigVersionResponse]:
    items, total = container.pipeline_configs.list(pipeline.id, offset, limit)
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
    config: AuthorizedConfig,
) -> PipelineConfigVersionResponse:
    return pipeline_config(config)


@router.get(
    "/pipeline-config-versions/{config_version_id}/resolved-definition",
    response_model=ResolvedPipelineDefinitionResponse,
)
def get_resolved_definition(
    config: AuthorizedConfig, container: Container
) -> ResolvedPipelineDefinitionResponse:
    # Clients may inspect backend-derived topology but cannot author or mutate it.
    return resolved_definition(
        container.pipeline_configs.get_resolved_definition(config.id)
    )
