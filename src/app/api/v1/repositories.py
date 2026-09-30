from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status

from app.api.dependencies import get_container
from app.api.mappers import repository_detail, repository_summary
from app.api.schemas.common import PageResponse
from app.api.schemas.repositories import (
    RepositoryCreateRequest,
    RepositoryDetailResponse,
    RepositorySummaryResponse,
)
from app.application.container import ApplicationContainer


router = APIRouter(tags=["repositories"])
Container = Annotated[ApplicationContainer, Depends(get_container)]


@router.post(
    "/pipelines/{pipeline_id}/repositories",
    response_model=RepositoryDetailResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_repository(
    pipeline_id: UUID,
    payload: RepositoryCreateRequest,
    container: Container,
) -> RepositoryDetailResponse:
    return repository_detail(
        container.repositories.create(
            pipeline_id=pipeline_id,
            provider=payload.provider,
            external_id=payload.external_id,
            full_name=payload.full_name,
            default_branch=payload.default_branch,
            repository_url=payload.repository_url,
        )
    )


@router.get(
    "/pipelines/{pipeline_id}/repositories",
    response_model=PageResponse[RepositorySummaryResponse],
)
def list_repositories(
    pipeline_id: UUID,
    container: Container,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> PageResponse[RepositorySummaryResponse]:
    items, total = container.repositories.list(pipeline_id, offset, limit)
    return PageResponse(
        items=[repository_summary(item) for item in items],
        offset=offset,
        limit=limit,
        total=total,
    )


@router.get("/repositories/{repository_id}", response_model=RepositoryDetailResponse)
def get_repository(
    repository_id: UUID, container: Container
) -> RepositoryDetailResponse:
    return repository_detail(container.repositories.get(repository_id))
