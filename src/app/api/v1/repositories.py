from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status

from app.api.dependencies import get_container
from app.api.mappers import repository_detail, repository_summary
from app.api.schemas.common import PageResponse
from app.api.schemas.repositories import (
    RepositoryCreateRequest,
    RepositoryCredentialCreateRequest,
    RepositoryCredentialResponse,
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
        container.repository_integrations.create_repository(
            pipeline_id=pipeline_id,
            provider=payload.provider,
            credential_id=payload.credential_id,
            repository_url=payload.repository_url,
        )
    )


@router.post(
    "/pipelines/{pipeline_id}/repository-credentials",
    response_model=RepositoryCredentialResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_repository_credential(
    pipeline_id: UUID,
    payload: RepositoryCredentialCreateRequest,
    container: Container,
) -> RepositoryCredentialResponse:
    credential = container.repository_integrations.create_credential(
        pipeline_id=pipeline_id,
        provider=payload.provider,
        credential_name=payload.credential_name,
        username=payload.username,
        pat_token=payload.pat_token,
        username_is_secret=payload.username_is_secret,
        description=payload.description,
    )
    return RepositoryCredentialResponse(
        id=credential.id,
        pipeline_id=credential.pipeline_id,
        provider=credential.provider,
        credential_name=credential.credential_name,
        username_is_secret=credential.username_is_secret,
        description=credential.description,
        created_at=credential.created_at,
    )


@router.get(
    "/pipelines/{pipeline_id}/repository-credentials",
    response_model=PageResponse[RepositoryCredentialResponse],
)
def list_repository_credentials(
    pipeline_id: UUID,
    container: Container,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> PageResponse[RepositoryCredentialResponse]:
    items, total = container.repository_integrations.list_credentials(
        pipeline_id, offset, limit
    )
    return PageResponse(
        items=[
            RepositoryCredentialResponse(
                id=item.id,
                pipeline_id=item.pipeline_id,
                provider=item.provider,
                credential_name=item.credential_name,
                username_is_secret=item.username_is_secret,
                description=item.description,
                created_at=item.created_at,
            )
            for item in items
        ],
        offset=offset,
        limit=limit,
        total=total,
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
