"""Authorized deployment target and versioned CD configuration APIs."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from app.auth.dependencies import (
    get_authorized_pipeline,
    get_authorized_pipeline_write,
    require_pipeline_read,
    require_pipeline_write,
)
from app.auth.models import AuthenticatedPrincipal
from app.core.dependencies import Container
from app.domain.pipelines.models import Pipeline
from app.schemas.deployments import (
    CDConfigurationResponse,
    CDConfigurationWrite,
    DeploymentStrategyResponse,
    DeploymentTargetResponse,
    DeploymentTargetWrite,
)
from app.services.deployment_service import DeploymentConfigurationService
from app.services.integrations.azure_provider import AzureProviderError

router = APIRouter(tags=["continuous-delivery"])
AuthorizedPipeline = Annotated[Pipeline, Depends(get_authorized_pipeline)]
AuthorizedPipelineWrite = Annotated[Pipeline, Depends(get_authorized_pipeline_write)]
PipelineReader = Annotated[AuthenticatedPrincipal, Depends(require_pipeline_read)]
PipelineWriter = Annotated[AuthenticatedPrincipal, Depends(require_pipeline_write)]


def _service(container: Container) -> DeploymentConfigurationService:
    service = container.deployments
    if service is None:
        raise HTTPException(
            status_code=503,
            detail="Continuous delivery configuration service is unavailable",
        )
    return service


def _safe_azure(operation):
    try:
        return operation()
    except AzureProviderError as exc:
        raise HTTPException(
            status_code=403 if exc.access_denied else 502, detail=exc.safe_message
        ) from exc


@router.get("/deployment-strategies", response_model=list[DeploymentStrategyResponse])
def list_deployment_strategies(_principal: PipelineReader, container: Container):
    return [
        DeploymentStrategyResponse.model_validate(item)
        for item in _service(container).strategies()
    ]


@router.get(
    "/pipelines/{pipeline_id}/deployment-targets",
    response_model=list[DeploymentTargetResponse],
)
def list_deployment_targets(
    pipeline: AuthorizedPipeline, principal: PipelineReader, container: Container
):
    return [
        DeploymentTargetResponse.model_validate(item)
        for item in _service(container).list_targets(
            principal.organization_id, pipeline.id
        )
    ]


@router.post(
    "/pipelines/{pipeline_id}/deployment-targets",
    response_model=DeploymentTargetResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_deployment_target(
    payload: DeploymentTargetWrite,
    pipeline: AuthorizedPipelineWrite,
    principal: PipelineWriter,
    container: Container,
):
    target = _safe_azure(
        lambda: _service(container).save_target(
            organization_id=principal.organization_id,
            project_id=pipeline.project_id,
            pipeline_id=pipeline.id,
            created_by_user_id=principal.user_id,
            **payload.model_dump(),
        )
    )
    return DeploymentTargetResponse.model_validate(target)


@router.put(
    "/pipelines/{pipeline_id}/deployment-targets/{target_id}",
    response_model=DeploymentTargetResponse,
)
def update_deployment_target(
    target_id: UUID,
    payload: DeploymentTargetWrite,
    pipeline: AuthorizedPipelineWrite,
    principal: PipelineWriter,
    container: Container,
):
    target = _safe_azure(
        lambda: _service(container).save_target(
            target_id=target_id,
            organization_id=principal.organization_id,
            project_id=pipeline.project_id,
            pipeline_id=pipeline.id,
            created_by_user_id=principal.user_id,
            **payload.model_dump(),
        )
    )
    return DeploymentTargetResponse.model_validate(target)


@router.get(
    "/pipelines/{pipeline_id}/cd-configurations",
    response_model=list[CDConfigurationResponse],
)
def list_cd_configurations(
    pipeline: AuthorizedPipeline, principal: PipelineReader, container: Container
):
    return [
        CDConfigurationResponse.model_validate(item)
        for item in _service(container).list_configurations(
            principal.organization_id, pipeline.id
        )
    ]


@router.post(
    "/pipelines/{pipeline_id}/cd-configurations",
    response_model=CDConfigurationResponse,
    status_code=status.HTTP_201_CREATED,
)
def publish_cd_configuration(
    payload: CDConfigurationWrite,
    pipeline: AuthorizedPipelineWrite,
    principal: PipelineWriter,
    container: Container,
):
    values = payload.model_dump()
    configuration = _service(container).publish_configuration(
        organization_id=principal.organization_id,
        pipeline_id=pipeline.id,
        created_by_user_id=principal.user_id,
        **values,
    )
    return CDConfigurationResponse.model_validate(configuration)
