from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, status

from app.core.dependencies import Container
from app.schemas.common import PageResponse
from app.schemas.repository import (
    RepositoryCreateRequest,
    RepositoryCredentialCreateRequest,
    RepositoryCredentialResponse,
    RepositoryResponse,
)

router = APIRouter(tags=["repositories"])
Offset = Annotated[int, Query(ge=0)]
Limit = Annotated[int, Query(ge=1, le=100)]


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
    return RepositoryCredentialResponse.model_validate(credential)


@router.get(
    "/pipelines/{pipeline_id}/repository-credentials",
    response_model=PageResponse[RepositoryCredentialResponse],
)
def list_repository_credentials(
    pipeline_id: UUID,
    container: Container,
    offset: Offset = 0,
    limit: Limit = 25,
) -> PageResponse[RepositoryCredentialResponse]:
    items, total = container.repository_integrations.list_credentials(
        pipeline_id, offset, limit
    )
    return PageResponse(
        items=[RepositoryCredentialResponse.model_validate(item) for item in items],
        offset=offset,
        limit=limit,
        total=total,
    )


@router.post(
    "/pipelines/{pipeline_id}/repositories",
    response_model=RepositoryResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_repository(
    pipeline_id: UUID,
    payload: RepositoryCreateRequest,
    container: Container,
) -> RepositoryResponse:
    repository = container.repository_integrations.create_repository(
        pipeline_id=pipeline_id,
        provider=payload.provider,
        credential_id=payload.credential_id,
        repository_url=payload.repository_url,
    )
    return RepositoryResponse.model_validate(repository)


@router.get(
    "/pipelines/{pipeline_id}/repositories",
    response_model=PageResponse[RepositoryResponse],
)
def list_repositories(
    pipeline_id: UUID,
    container: Container,
    offset: Offset = 0,
    limit: Limit = 25,
) -> PageResponse[RepositoryResponse]:
    items, total = container.repository_integrations.list_repositories(
        pipeline_id, offset, limit
    )
    return PageResponse(
        items=[RepositoryResponse.model_validate(item) for item in items],
        offset=offset,
        limit=limit,
        total=total,
    )


@router.get("/repositories/{repository_id}", response_model=RepositoryResponse)
def get_repository(repository_id: UUID, container: Container) -> RepositoryResponse:
    return RepositoryResponse.model_validate(
        container.repository_integrations.get_repository(repository_id)
    )


@router.get("/repositories/{repository_id}/branches", response_model=list[str])
def list_repository_branches(repository_id: UUID, container: Container) -> list[str]:
    return list(container.repository_integrations.list_branches(repository_id))
