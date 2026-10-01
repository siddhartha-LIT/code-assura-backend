from collections.abc import Generator
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, status
from sqlalchemy.orm import Session

from repository_integration_service.config import settings
from repository_integration_service.database import get_session
from repository_integration_service.models import (
    ConnectedRepository,
    GitProvider,
    RepositoryCredential,
)
from repository_integration_service.providers import (
    InvalidRepositoryAccess,
    ProviderClient,
    ProviderUnavailable,
)
from repository_integration_service.schemas import (
    CredentialCreate,
    CredentialResponse,
    CredentialsPage,
    RepositoriesPage,
    RepositoryCreate,
    RepositoryResponse,
)
from repository_integration_service.security import (
    CredentialCipher,
    EncryptionNotConfigured,
    require_service_key,
)
from repository_integration_service.service import (
    IntegrationService,
    ResourceConflict,
    ResourceNotFound,
)

router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_service_key)])
SessionDep = Annotated[Session, Depends(get_session)]


def get_integration_service(
    session: SessionDep,
) -> Generator[IntegrationService, None, None]:
    yield IntegrationService(
        session,
        CredentialCipher(settings.credential_encryption_key),
        ProviderClient(settings.provider_timeout_seconds),
    )


ServiceDep = Annotated[IntegrationService, Depends(get_integration_service)]


@router.get("/options")
def get_options() -> dict[str, list[str]]:
    return {"providers": [provider.value for provider in GitProvider]}


def _credential_response(item: RepositoryCredential) -> CredentialResponse:
    return CredentialResponse(
        id=item.id,
        scope_id=item.scope_id,
        provider=item.provider,
        username_is_secret=item.username_is_secret,
        description=item.description,
        created_at=item.created_at,
    )


def _repository_response(item: ConnectedRepository) -> RepositoryResponse:
    return RepositoryResponse.model_validate(item)


@router.post(
    "/credentials",
    response_model=CredentialResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_credential(
    payload: CredentialCreate, service: ServiceDep
) -> CredentialResponse:
    try:
        item = service.create_credential(
            credential_id=payload.id,
            scope_id=payload.scope_id,
            provider=payload.provider,
            username=payload.username,
            pat_token=payload.pat_token.get_secret_value(),
            username_is_secret=payload.username_is_secret,
            description=payload.description,
        )
    except EncryptionNotConfigured as exc:
        raise HTTPException(503, str(exc)) from exc
    except ResourceConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    return _credential_response(item)


@router.get("/scopes/{scope_id}/credentials", response_model=CredentialsPage)
def list_credentials(
    scope_id: UUID,
    service: ServiceDep,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> CredentialsPage:
    items, total = service.list_credentials(scope_id, offset, limit)
    return CredentialsPage(
        items=[_credential_response(item) for item in items],
        offset=offset,
        limit=limit,
        total=total,
    )


@router.post(
    "/repositories",
    response_model=RepositoryResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_repository(
    payload: RepositoryCreate, service: ServiceDep
) -> RepositoryResponse:
    try:
        item = service.create_repository(
            scope_id=payload.scope_id,
            provider=payload.provider,
            credential_id=payload.credential_id,
            repository_url=payload.repository_url,
        )
    except ResourceNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except (InvalidRepositoryAccess, ResourceConflict) as exc:
        raise HTTPException(
            422 if isinstance(exc, InvalidRepositoryAccess) else 409, str(exc)
        ) from exc
    except ProviderUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except EncryptionNotConfigured as exc:
        raise HTTPException(503, str(exc)) from exc
    return _repository_response(item)


@router.get("/scopes/{scope_id}/repositories", response_model=RepositoriesPage)
def list_repositories(
    scope_id: UUID,
    service: ServiceDep,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> RepositoriesPage:
    items, total = service.list_repositories(scope_id, offset, limit)
    return RepositoriesPage(
        items=[_repository_response(item) for item in items],
        offset=offset,
        limit=limit,
        total=total,
    )


app = FastAPI(title="Repository Integration Service", version="1.0.0")
app.include_router(router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
