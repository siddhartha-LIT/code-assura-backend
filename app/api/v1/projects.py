from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status

from app.core.container import ApplicationContainer
from app.core.dependencies import get_container
from app.domain.projects.models import ProjectStatus
from app.schemas.common import PageResponse
from app.schemas.mappers import (
    pipeline_summary,
    project_detail,
    project_summary,
)
from app.schemas.projects import (
    ProjectCreateRequest,
    ProjectDetailResponse,
    ProjectSummaryResponse,
)

router = APIRouter(prefix="/projects", tags=["projects"])
Container = Annotated[ApplicationContainer, Depends(get_container)]


def _enrich_with_pipelines(
    project_response: ProjectSummaryResponse | ProjectDetailResponse,
    container: Container,
) -> ProjectSummaryResponse | ProjectDetailResponse:
    pipelines, _ = container.pipelines.list(project_response.id, 0, 1000)
    project_response.pipelines = [pipeline_summary(p) for p in pipelines]

    has_failed = False
    is_not_configured = False

    if not pipelines:
        is_not_configured = True
    else:
        for p in pipelines:
            if not p.current_config_version_id:
                is_not_configured = True
                break

            runs, _ = container.pipeline_runs.list(p.id, 0, 1)
            if not runs:
                is_not_configured = True
                break

            latest_run = runs[0]
            if latest_run.status in {"FAILED", "BLOCKED", "CANCELLED"}:
                has_failed = True

    if is_not_configured:
        computed_status = ProjectStatus.NOT_CONFIGURED
    elif has_failed:
        computed_status = ProjectStatus.FAILED
    else:
        computed_status = ProjectStatus.SUCCESS

    if project_response.status != computed_status:
        project_response.status = computed_status
        container.projects.update_status(project_response.id, computed_status)

    return project_response


@router.post(
    "", response_model=ProjectDetailResponse, status_code=status.HTTP_201_CREATED
)
def create_project(
    payload: ProjectCreateRequest, container: Container
) -> ProjectDetailResponse:
    project_res = project_detail(
        container.projects.create(payload.name, payload.description)
    )
    return _enrich_with_pipelines(project_res, container)


@router.get("", response_model=PageResponse[ProjectSummaryResponse])
def list_projects(
    container: Container,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> PageResponse[ProjectSummaryResponse]:
    items, total = container.projects.list(offset, limit)
    enriched_items = [
        _enrich_with_pipelines(project_summary(item), container) for item in items
    ]
    return PageResponse(
        items=enriched_items,
        offset=offset,
        limit=limit,
        total=total,
    )


@router.get("/{project_id}", response_model=ProjectDetailResponse)
def get_project(project_id: UUID, container: Container) -> ProjectDetailResponse:
    project_res = project_detail(container.projects.get(project_id))
    return _enrich_with_pipelines(project_res, container)
