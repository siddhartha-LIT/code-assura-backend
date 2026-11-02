from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, status

from app.auth.dependencies import (
    get_authorized_pipeline,
    get_authorized_run,
    get_authorized_run_execution,
    require_pipeline_execute,
    require_run_read,
)
from app.auth.models import AuthenticatedPrincipal
from app.core.container import ApplicationContainer
from app.core.dependencies import get_container
from app.domain.pipelines.models import Pipeline
from app.domain.releases import Release
from app.domain.runs.models import PipelineRun
from app.schemas.common import PageResponse
from app.schemas.releases import (
    ExecutionJobResponse,
    ReleaseArtifactResponse,
    ReleaseCreateRequest,
    ReleaseHandoffResponse,
    ReleaseResponse,
)

router = APIRouter(tags=["releases"])
Container = Annotated[ApplicationContainer, Depends(get_container)]


def _response(release: Release) -> ReleaseResponse:
    return ReleaseResponse(
        id=release.id,
        organization_id=release.organization_id,
        project_id=release.project_id,
        pipeline_id=release.pipeline_id,
        run_id=release.run_id,
        pipeline_config_version_id=release.pipeline_config_version_id,
        repository_id=release.repository_id,
        source_commit=release.source_commit,
        deployment_target_id=release.deployment_target_id,
        azure_connection_id=release.azure_connection_id,
        registry_resource_id=release.registry_resource_id,
        image_reference=release.image_reference,
        image_digest=release.image_digest,
        status=release.status,
        created_by_user_id=release.created_by_user_id,
        created_at=release.created_at,
        artifacts=[
            ReleaseArtifactResponse(
                id=item.id,
                kind=item.kind,
                reference=item.reference,
                digest_algorithm=item.digest_algorithm,
                digest=item.digest,
                sanitized_metadata=item.sanitized_metadata,
                created_at=item.created_at,
            )
            for item in release.artifacts
        ],
    )


@router.post(
    "/runs/{run_id}/releases",
    response_model=ReleaseResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_release(
    run: Annotated[PipelineRun, Depends(get_authorized_run_execution)],
    payload: ReleaseCreateRequest,
    container: Container,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_pipeline_execute)],
    idempotency_key: Annotated[
        str | None, Header(alias="Idempotency-Key", max_length=255)
    ] = None,
) -> ReleaseResponse:
    release = container.releases.create_verified(
        organization_id=principal.organization_id,
        user_id=principal.user_id,
        run_id=run.id,
        deployment_target_id=payload.deployment_target_id,
        idempotency_key=idempotency_key,
    )
    return _response(release)


@router.get("/runs/{run_id}/releases", response_model=list[ReleaseResponse])
def list_run_releases(
    run: Annotated[PipelineRun, Depends(get_authorized_run)],
    container: Container,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_run_read)],
) -> list[ReleaseResponse]:
    return [
        _response(item)
        for item in container.releases.list_by_run(principal.organization_id, run.id)
    ]


@router.get(
    "/pipelines/{pipeline_id}/releases", response_model=PageResponse[ReleaseResponse]
)
def list_pipeline_releases(
    pipeline: Annotated[Pipeline, Depends(get_authorized_pipeline)],
    container: Container,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_run_read)],
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> PageResponse[ReleaseResponse]:
    items, total = container.releases.list(
        principal.organization_id, pipeline.id, offset, limit
    )
    return PageResponse(
        items=[_response(item) for item in items],
        offset=offset,
        limit=limit,
        total=total,
    )


@router.get("/releases/{release_id}", response_model=ReleaseResponse)
def get_release(
    release_id: UUID,
    container: Container,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_run_read)],
) -> ReleaseResponse:
    return _response(container.releases.get(principal.organization_id, release_id))


@router.get("/releases/{release_id}/handoff", response_model=ReleaseHandoffResponse)
def resolve_release_handoff(
    release_id: UUID,
    container: Container,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_pipeline_execute)],
    cd_configuration_id: UUID | None = None,
) -> ReleaseHandoffResponse:
    handoff = container.releases.resolve_handoff(
        principal.organization_id, release_id, cd_configuration_id
    )
    return ReleaseHandoffResponse(
        release=_response(handoff.release),
        cd_configuration_id=handoff.cd_configuration_id,
        deployment_target_id=handoff.deployment_target_id,
        azure_connection_id=handoff.azure_connection_id,
        strategy_key=handoff.strategy_key,
        environment=handoff.environment,
    )


@router.get("/runs/{run_id}/execution-job", response_model=ExecutionJobResponse)
def get_execution_job(
    run: Annotated[PipelineRun, Depends(get_authorized_run)],
    container: Container,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_run_read)],
) -> ExecutionJobResponse:
    return ExecutionJobResponse.model_validate(
        container.execution_queue.get_for_run(principal.organization_id, run.id),
        from_attributes=True,
    )


@router.post("/execution-jobs/{job_id}/cancel", response_model=ExecutionJobResponse)
def cancel_execution_job(
    job_id: UUID,
    container: Container,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_pipeline_execute)],
) -> ExecutionJobResponse:
    job = container.execution_queue.cancel(principal.organization_id, job_id)
    container.pipeline_runs.cancel(job.run_id)
    return ExecutionJobResponse.model_validate(job, from_attributes=True)
