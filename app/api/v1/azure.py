"""Organization-scoped Microsoft Azure connection APIs."""

from collections.abc import Callable
from typing import Annotated, TypeVar
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from app.auth.dependencies import require_cloud_manage, require_cloud_read
from app.auth.models import AuthenticatedPrincipal
from app.core.dependencies import Container
from app.schemas.azure import (
    AzureConnectionResponse,
    AzureConnectionWrite,
    AzureResourceResponse,
    AzureRunnerBindingResponse,
    AzureRunnerBindingWrite,
    AzureRunnerReadinessResponse,
    AzureValidationResponse,
)
from app.schemas.common import PageResponse
from app.services.azure_connection_service import AzureConnectionService
from app.services.azure_runner_binding_service import AzureRunnerBindingService
from app.services.integrations.azure_provider import AzureProviderError

router = APIRouter(prefix="/azure", tags=["azure"])
Offset = Annotated[int, Query(ge=0)]
Limit = Annotated[int, Query(ge=1, le=100)]
SubscriptionId = Annotated[str, Query(min_length=1, max_length=64)]
AzureReader = Annotated[AuthenticatedPrincipal, Depends(require_cloud_read)]
AzureManager = Annotated[AuthenticatedPrincipal, Depends(require_cloud_manage)]
T = TypeVar("T")


def _service(container: Container) -> AzureConnectionService:
    service = container.azure_connections
    if service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Azure integration service is unavailable",
        )
    return service


def _runner_service(container: Container) -> AzureRunnerBindingService:
    service = container.azure_runner_bindings
    if service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Azure runner binding service is unavailable",
        )
    return service


def _azure_call(operation: Callable[[], T]) -> T:
    try:
        return operation()
    except AzureProviderError as exc:
        raise HTTPException(
            status_code=(
                status.HTTP_403_FORBIDDEN
                if exc.access_denied
                else status.HTTP_502_BAD_GATEWAY
            ),
            detail=exc.safe_message,
        ) from exc


@router.get(
    "/connections",
    response_model=PageResponse[AzureConnectionResponse],
)
def list_azure_connections(
    principal: AzureReader,
    container: Container,
    offset: Offset = 0,
    limit: Limit = 25,
) -> PageResponse[AzureConnectionResponse]:
    items, total = _service(container).list(principal.organization_id, offset, limit)
    return PageResponse(
        items=[AzureConnectionResponse.model_validate(item) for item in items],
        offset=offset,
        limit=limit,
        total=total,
    )


@router.post(
    "/connections",
    response_model=AzureConnectionResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_azure_connection(
    payload: AzureConnectionWrite,
    principal: AzureManager,
    container: Container,
) -> AzureConnectionResponse:
    connection = _service(container).create(
        organization_id=principal.organization_id,
        created_by_user_id=principal.user_id,
        **payload.model_dump(),
    )
    return AzureConnectionResponse.model_validate(connection)


@router.get(
    "/connections/{connection_id}",
    response_model=AzureConnectionResponse,
)
def get_azure_connection(
    connection_id: UUID,
    principal: AzureReader,
    container: Container,
) -> AzureConnectionResponse:
    connection = _service(container).get(principal.organization_id, connection_id)
    return AzureConnectionResponse.model_validate(connection)


@router.put(
    "/connections/{connection_id}",
    response_model=AzureConnectionResponse,
)
def update_azure_connection(
    connection_id: UUID,
    payload: AzureConnectionWrite,
    principal: AzureManager,
    container: Container,
) -> AzureConnectionResponse:
    connection = _service(container).update(
        organization_id=principal.organization_id,
        connection_id=connection_id,
        **payload.model_dump(),
    )
    return AzureConnectionResponse.model_validate(connection)


@router.delete(
    "/connections/{connection_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_azure_connection(
    connection_id: UUID,
    principal: AzureManager,
    container: Container,
) -> Response:
    _service(container).delete(principal.organization_id, connection_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/connections/{connection_id}/validate",
    response_model=AzureValidationResponse,
)
def validate_azure_connection(
    connection_id: UUID,
    principal: AzureManager,
    container: Container,
) -> AzureValidationResponse:
    result = _service(container).validate(principal.organization_id, connection_id)
    return AzureValidationResponse(
        connection=AzureConnectionResponse.model_validate(result.connection),
        valid=result.valid,
        subscriptions=[
            AzureResourceResponse.model_validate(item) for item in result.subscriptions
        ],
    )


@router.get(
    "/connections/{connection_id}/subscriptions",
    response_model=list[AzureResourceResponse],
)
def list_azure_subscriptions(
    connection_id: UUID,
    principal: AzureReader,
    container: Container,
) -> list[AzureResourceResponse]:
    resources = _azure_call(
        lambda: _service(container).subscriptions(
            principal.organization_id, connection_id
        )
    )
    return [AzureResourceResponse.model_validate(item) for item in resources]


def _resources(
    operation: Callable[[UUID, UUID, str], tuple],
    principal: AuthenticatedPrincipal,
    connection_id: UUID,
    subscription_id: str,
) -> list[AzureResourceResponse]:
    resources = _azure_call(
        lambda: operation(principal.organization_id, connection_id, subscription_id)
    )
    return [AzureResourceResponse.model_validate(item) for item in resources]


@router.get(
    "/connections/{connection_id}/resource-groups",
    response_model=list[AzureResourceResponse],
)
def list_azure_resource_groups(
    connection_id: UUID,
    subscription_id: SubscriptionId,
    principal: AzureReader,
    container: Container,
) -> list[AzureResourceResponse]:
    return _resources(
        _service(container).resource_groups,
        principal,
        connection_id,
        subscription_id,
    )


@router.get(
    "/connections/{connection_id}/registries",
    response_model=list[AzureResourceResponse],
)
def list_azure_registries(
    connection_id: UUID,
    subscription_id: SubscriptionId,
    principal: AzureReader,
    container: Container,
) -> list[AzureResourceResponse]:
    return _resources(
        _service(container).registries,
        principal,
        connection_id,
        subscription_id,
    )


@router.get(
    "/connections/{connection_id}/container-apps",
    response_model=list[AzureResourceResponse],
)
def list_azure_container_apps(
    connection_id: UUID,
    subscription_id: SubscriptionId,
    principal: AzureReader,
    container: Container,
) -> list[AzureResourceResponse]:
    return _resources(
        _service(container).container_apps,
        principal,
        connection_id,
        subscription_id,
    )


@router.get(
    "/connections/{connection_id}/container-app-environments",
    response_model=list[AzureResourceResponse],
)
def list_azure_container_app_environments(
    connection_id: UUID,
    subscription_id: SubscriptionId,
    principal: AzureReader,
    container: Container,
) -> list[AzureResourceResponse]:
    return _resources(
        _service(container).container_app_environments,
        principal,
        connection_id,
        subscription_id,
    )


@router.get(
    "/connections/{connection_id}/container-app-jobs",
    response_model=list[AzureResourceResponse],
)
def list_azure_container_app_jobs(
    connection_id: UUID,
    subscription_id: SubscriptionId,
    principal: AzureReader,
    container: Container,
) -> list[AzureResourceResponse]:
    return _resources(
        _service(container).container_app_jobs,
        principal,
        connection_id,
        subscription_id,
    )


@router.get(
    "/connections/{connection_id}/managed-identities",
    response_model=list[AzureResourceResponse],
)
def list_azure_managed_identities(
    connection_id: UUID,
    subscription_id: SubscriptionId,
    principal: AzureReader,
    container: Container,
) -> list[AzureResourceResponse]:
    return _resources(
        _service(container).managed_identities,
        principal,
        connection_id,
        subscription_id,
    )


@router.get(
    "/runner-binding",
    response_model=AzureRunnerBindingResponse,
)
def get_runner_binding(
    principal: AzureReader,
    container: Container,
) -> AzureRunnerBindingResponse:
    binding = _runner_service(container).get(principal.organization_id)
    return AzureRunnerBindingResponse.model_validate(binding)


@router.put(
    "/runner-binding",
    response_model=AzureRunnerBindingResponse,
)
def configure_runner_binding(
    payload: AzureRunnerBindingWrite,
    principal: AzureManager,
    container: Container,
) -> AzureRunnerBindingResponse:
    binding = _runner_service(container).configure(
        organization_id=principal.organization_id,
        actor_user_id=principal.user_id,
        **payload.model_dump(),
    )
    return AzureRunnerBindingResponse.model_validate(binding)


@router.get(
    "/runner-binding/readiness",
    response_model=AzureRunnerReadinessResponse,
)
def get_runner_readiness(
    principal: AzureReader,
    container: Container,
) -> AzureRunnerReadinessResponse:
    readiness = _runner_service(container).readiness(principal.organization_id)
    return AzureRunnerReadinessResponse.model_validate(readiness)
