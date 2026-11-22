from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.auth.dependencies import (
    require_pipeline_execute,
    require_project_read,
    require_project_write,
)
from app.auth.models import AuthenticatedPrincipal
from app.core.container import ApplicationContainer
from app.core.dependencies import get_container
from app.schemas.common import PageResponse
from app.schemas.performance import (
    PerformanceConfigurationResponse,
    PerformanceConfigurationWrite,
    PerformanceExecutionResponse,
    PerformanceExecutionWrite,
)

router = APIRouter(prefix="/projects/{project_id}/performance", tags=["performance"])


def _service(container):
    if container.performance is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Performance persistence requires the database-backed runtime",
        )
    return container.performance


def _config(row):
    return PerformanceConfigurationResponse(
        id=row.id,
        project_id=UUID(row.project_id),
        version=row.version,
        environment=row.environment,
        engine=row.engine,
        test_type=row.test_type,
        target_url=row.target_url,
        script_path=row.script_path,
        workload=row.workload,
        thresholds=row.thresholds,
        blocking=row.blocking,
        approval_required=row.approval_required,
        created_at=row.created_at,
    )


def _execution(row):
    blocking = bool(row.configuration_snapshot.get("blocking", False))
    return PerformanceExecutionResponse(
        id=row.id,
        project_id=UUID(row.project_id),
        configuration_id=row.configuration_id,
        release_bundle_id=row.release_bundle_id,
        component_id=row.component_id,
        environment=row.environment,
        artifact_digest=row.artifact_digest,
        status=row.status,
        metrics=row.metrics or {},
        threshold_results=row.threshold_results or [],
        stdout=row.stdout,
        stderr=row.stderr,
        failure_reason=row.failure_reason,
        promotion_blocked=blocking and row.status != "PASSED",
        created_at=row.created_at,
        started_at=row.started_at,
        finished_at=row.finished_at,
    )


@router.post(
    "/configurations", response_model=PerformanceConfigurationResponse, status_code=201
)
def create_configuration(
    project_id: UUID,
    payload: PerformanceConfigurationWrite,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_project_write)],
):
    container.projects.get_for_organization(project_id, principal.organization_id)
    return _config(
        _service(container).create_configuration(
            principal.organization_id, project_id, principal.user_id, payload
        )
    )


@router.get(
    "/configurations", response_model=PageResponse[PerformanceConfigurationResponse]
)
def list_configurations(
    project_id: UUID,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_project_read)],
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
):
    container.projects.get_for_organization(project_id, principal.organization_id)
    rows, total = _service(container).list_configurations(
        principal.organization_id, project_id, offset, limit
    )
    return PageResponse(
        items=[_config(row) for row in rows], offset=offset, limit=limit, total=total
    )


@router.post(
    "/configurations/{configuration_id}/executions",
    response_model=PerformanceExecutionResponse,
    status_code=202,
)
def enqueue_execution(
    project_id: UUID,
    configuration_id: UUID,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_pipeline_execute)],
    payload: PerformanceExecutionWrite | None = None,
):
    container.projects.get_for_organization(project_id, principal.organization_id)
    return _execution(
        _service(container).enqueue(
            principal.organization_id, project_id, configuration_id, payload
        )
    )


@router.post(
    "/executions/{execution_id}/approve", response_model=PerformanceExecutionResponse
)
def approve_execution(
    project_id: UUID,
    execution_id: UUID,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_pipeline_execute)],
):
    container.projects.get_for_organization(project_id, principal.organization_id)
    return _execution(
        _service(container).approve(
            principal.organization_id, project_id, execution_id, principal.user_id
        )
    )


@router.get("/executions", response_model=PageResponse[PerformanceExecutionResponse])
def list_executions(
    project_id: UUID,
    container: Annotated[ApplicationContainer, Depends(get_container)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_project_read)],
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
):
    container.projects.get_for_organization(project_id, principal.organization_id)
    rows, total = _service(container).list_executions(
        principal.organization_id, project_id, offset, limit
    )
    return PageResponse(
        items=[_execution(row) for row in rows], offset=offset, limit=limit, total=total
    )
