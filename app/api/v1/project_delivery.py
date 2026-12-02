"""Tenant-scoped multi-component project delivery APIs."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from app.auth.dependencies import (
    require_pipeline_execute,
    require_pipeline_read,
    require_pipeline_write,
)
from app.auth.models import AuthenticatedPrincipal
from app.core.container import ApplicationContainer
from app.core.dependencies import get_container
from app.schemas.project_delivery import (
    ApprovalDecisionResponse,
    ApprovalDecisionWrite,
    DeploymentStrategyDecisionWrite,
    ProjectCDConfigurationResponse,
    ProjectCDConfigurationWrite,
    ProjectDeploymentCapabilitiesResponse,
    ProjectDeploymentPlanResponse,
    ProjectDeploymentResponse,
    ProjectDeploymentRollbackWrite,
    ProjectDeploymentWrite,
    ProjectReleaseBundleResponse,
    ProjectReleaseBundleWrite,
    QAEvidenceResponse,
    QAEvidenceWrite,
    RegistryBindingResponse,
    RegistryBindingWrite,
)

router = APIRouter(prefix="/projects/{project_id}", tags=["project delivery"])
Container = Annotated[ApplicationContainer, Depends(get_container)]
Reader = Annotated[AuthenticatedPrincipal, Depends(require_pipeline_read)]
Writer = Annotated[AuthenticatedPrincipal, Depends(require_pipeline_write)]
Executor = Annotated[AuthenticatedPrincipal, Depends(require_pipeline_execute)]


@router.get(
    "/deployment-capabilities",
    response_model=ProjectDeploymentCapabilitiesResponse,
)
def deployment_capabilities(project_id: UUID, container: Container, principal: Reader):
    return container.project_delivery.deployment_capabilities(
        principal.organization_id, project_id
    )


@router.get(
    "/component-registry-bindings", response_model=list[RegistryBindingResponse]
)
def list_registry_bindings(project_id: UUID, container: Container, principal: Reader):
    return container.project_delivery.list_registry_bindings(
        principal.organization_id, project_id
    )


@router.put(
    "/component-registry-bindings/{component_id}",
    response_model=RegistryBindingResponse,
)
def save_registry_binding(
    project_id: UUID,
    component_id: UUID,
    payload: RegistryBindingWrite,
    container: Container,
    principal: Writer,
):
    if component_id != payload.component_id:
        from fastapi import HTTPException

        raise HTTPException(
            status_code=422, detail="component path and body must match"
        )
    return container.project_delivery.save_registry_binding(
        principal.organization_id, project_id, principal.user_id, payload
    )


@router.get("/release-bundles", response_model=list[ProjectReleaseBundleResponse])
def list_bundles(project_id: UUID, container: Container, principal: Reader):
    return container.project_delivery.list_bundles(
        principal.organization_id, project_id
    )


@router.post(
    "/release-bundles",
    response_model=ProjectReleaseBundleResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_bundle(
    project_id: UUID,
    payload: ProjectReleaseBundleWrite,
    container: Container,
    principal: Writer,
):
    return container.project_delivery.create_bundle(
        principal.organization_id, project_id, principal.user_id, payload
    )


@router.get("/cd-configurations", response_model=list[ProjectCDConfigurationResponse])
def list_configurations(project_id: UUID, container: Container, principal: Reader):
    return container.project_delivery.list_configurations(
        principal.organization_id, project_id
    )


@router.post(
    "/cd-configurations",
    response_model=ProjectCDConfigurationResponse,
    status_code=status.HTTP_201_CREATED,
)
def publish_configuration(
    project_id: UUID,
    payload: ProjectCDConfigurationWrite,
    container: Container,
    principal: Writer,
):
    return container.project_delivery.publish_configuration(
        principal.organization_id, project_id, principal.user_id, payload
    )


@router.get("/deployments", response_model=list[ProjectDeploymentResponse])
def list_deployments(project_id: UUID, container: Container, principal: Reader):
    return container.project_delivery.list_deployments(
        principal.organization_id, project_id
    )


@router.get(
    "/deployments/{deployment_id}/plan",
    response_model=ProjectDeploymentPlanResponse,
)
def get_deployment_plan(
    project_id: UUID,
    deployment_id: UUID,
    container: Container,
    principal: Reader,
):
    return container.project_delivery.deployment_plan(
        principal.organization_id, project_id, deployment_id
    )


@router.post(
    "/deployments",
    response_model=ProjectDeploymentResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def create_deployment(
    project_id: UUID,
    payload: ProjectDeploymentWrite,
    container: Container,
    principal: Executor,
):
    return container.project_delivery.create_deployment(
        principal.organization_id, project_id, principal.user_id, payload
    )


@router.post(
    "/deployments/{deployment_id}/execute",
    response_model=ProjectDeploymentResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def execute_deployment(
    project_id: UUID,
    deployment_id: UUID,
    container: Container,
    principal: Executor,
):
    return await container.project_delivery.execute_deployment(
        principal.organization_id,
        project_id,
        deployment_id,
        actor_user_id=principal.user_id,
    )


@router.post(
    "/deployments/{deployment_id}/rollback",
    response_model=ProjectDeploymentResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def rollback_deployment_component(
    project_id: UUID,
    deployment_id: UUID,
    payload: ProjectDeploymentRollbackWrite,
    container: Container,
    principal: Executor,
):
    return await container.project_delivery.rollback_component(
        principal.organization_id,
        project_id,
        deployment_id,
        payload.component_id,
        actor_user_id=principal.user_id,
    )


@router.post(
    "/deployments/{deployment_id}/strategy-decision",
    response_model=ProjectDeploymentResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def decide_deployment_strategy(
    project_id: UUID,
    deployment_id: UUID,
    payload: DeploymentStrategyDecisionWrite,
    container: Container,
    principal: Executor,
):
    return await container.project_delivery.decide_deployment_strategy(
        principal.organization_id,
        project_id,
        deployment_id,
        payload.component_id,
        payload.action,
        actor_user_id=principal.user_id,
    )


@router.post(
    "/deployments/{deployment_id}/cancel",
    response_model=ProjectDeploymentResponse,
)
def cancel_deployment(
    project_id: UUID,
    deployment_id: UUID,
    container: Container,
    principal: Executor,
):
    return container.project_delivery.cancel_deployment(
        principal.organization_id, project_id, deployment_id
    )


@router.get(
    "/deployments/{deployment_id}/approvals",
    response_model=list[ApprovalDecisionResponse],
)
def list_approvals(
    project_id: UUID,
    deployment_id: UUID,
    container: Container,
    principal: Reader,
):
    return container.project_delivery.list_approvals(
        principal.organization_id, project_id, deployment_id
    )


@router.post(
    "/deployments/{deployment_id}/approvals",
    response_model=ApprovalDecisionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def record_approval(
    project_id: UUID,
    deployment_id: UUID,
    payload: ApprovalDecisionWrite,
    container: Container,
    principal: Executor,
):
    return await container.project_delivery.approve_and_promote(
        principal.organization_id,
        project_id,
        deployment_id,
        principal.user_id,
        payload,
    )


@router.get(
    "/deployments/{deployment_id}/qa-evidence",
    response_model=list[QAEvidenceResponse],
)
def list_qa_evidence(
    project_id: UUID,
    deployment_id: UUID,
    container: Container,
    principal: Reader,
):
    return container.project_delivery.list_qa_evidence(
        principal.organization_id, project_id, deployment_id
    )


@router.post(
    "/deployments/{deployment_id}/qa-evidence",
    response_model=QAEvidenceResponse,
    status_code=status.HTTP_201_CREATED,
)
def record_qa_evidence(
    project_id: UUID,
    deployment_id: UUID,
    payload: QAEvidenceWrite,
    container: Container,
    principal: Executor,
):
    try:
        return container.project_delivery.record_qa_evidence(
            principal.organization_id,
            project_id,
            deployment_id,
            principal.user_id,
            payload,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
