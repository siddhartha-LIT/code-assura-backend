from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status

from app.api.dependencies import get_container
from app.api.mappers import project_detail, project_summary
from app.api.schemas.common import PageResponse
from app.api.schemas.projects import (
    ProjectCreateRequest,
    ProjectDetailResponse,
    ProjectSummaryResponse,
)
from app.application.container import ApplicationContainer


router = APIRouter(prefix="/projects", tags=["projects"])
Container = Annotated[ApplicationContainer, Depends(get_container)]


@router.post("", response_model=ProjectDetailResponse, status_code=status.HTTP_201_CREATED)
def create_project(
    payload: ProjectCreateRequest, container: Container
) -> ProjectDetailResponse:
    return project_detail(
        container.projects.create(payload.name, payload.description)
    )


@router.get("", response_model=PageResponse[ProjectSummaryResponse])
def list_projects(
    container: Container,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> PageResponse[ProjectSummaryResponse]:
    items, total = container.projects.list(offset, limit)
    return PageResponse(
        items=[project_summary(item) for item in items],
        offset=offset,
        limit=limit,
        total=total,
    )


@router.get("/{project_id}", response_model=ProjectDetailResponse)
def get_project(project_id: UUID, container: Container) -> ProjectDetailResponse:
    return project_detail(container.projects.get(project_id))
