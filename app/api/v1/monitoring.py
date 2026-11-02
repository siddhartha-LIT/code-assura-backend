"""Authorized, read-only monitoring query endpoints."""

import re
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.auth.dependencies import require_log_read, require_pipeline_read
from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings as container_settings
from app.core.container import ApplicationContainer
from app.core.dependencies import get_container
from app.schemas.monitoring import (
    MonitoringLogPage,
    MonitoringOverview,
    MonitoringServicePage,
)
from app.services.monitoring_logs import log_window
from app.services.monitoring_service import MonitoringQueryService, monitoring_window

router = APIRouter(prefix="/monitoring", tags=["monitoring"])
Container = Annotated[ApplicationContainer, Depends(get_container)]
Reader = Annotated[AuthenticatedPrincipal, Depends(require_pipeline_read)]
LogReader = Annotated[AuthenticatedPrincipal, Depends(require_log_read)]
ENVIRONMENT_PATTERN = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")


def _window(start: datetime | None, end: datetime | None):
    try:
        return monitoring_window(start, end)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _environment(value: str | None) -> str | None:
    normalized = value.strip().casefold() if value else None
    if normalized and not ENVIRONMENT_PATTERN.fullmatch(normalized):
        raise HTTPException(status_code=422, detail="invalid environment filter")
    return normalized


@router.get("/overview", response_model=MonitoringOverview)
async def monitoring_overview(
    project_id: UUID,
    container: Container,
    principal: Reader,
    environment: str | None = None,
    component_id: UUID | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
):
    start_at, end_at = _window(start, end)
    return await MonitoringQueryService(
        container.projects,
        container.project_delivery,
        container.monitoring_telemetry,
        container_settings.monitoring_max_targets_per_query,
    ).live_overview(
        principal.organization_id,
        project_id,
        start_at,
        end_at,
        _environment(environment),
        component_id,
    )


@router.get("/services", response_model=MonitoringServicePage)
async def monitoring_services(
    project_id: UUID,
    container: Container,
    principal: Reader,
    environment: str | None = None,
    component_id: UUID | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
):
    start_at, end_at = _window(start, end)
    return await MonitoringQueryService(
        container.projects,
        container.project_delivery,
        container.monitoring_telemetry,
        container_settings.monitoring_max_targets_per_query,
    ).live_services(
        principal.organization_id,
        project_id,
        start_at,
        end_at,
        _environment(environment),
        component_id,
        offset,
        limit,
    )


@router.get("/logs", response_model=MonitoringLogPage)
async def monitoring_logs(
    request: Request,
    project_id: UUID,
    container: Container,
    principal: LogReader,
    environment: str | None = None,
    component_id: UUID | None = None,
    text: Annotated[str | None, Query(max_length=256)] = None,
    severity: Annotated[
        str | None, Query(pattern="^(TRACE|DEBUG|INFO|WARNING|ERROR|CRITICAL)$")
    ] = None,
    start: datetime | None = None,
    end: datetime | None = None,
    cursor: Annotated[int | None, Query(ge=0)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
):
    try:
        start_at, end_at = log_window(start, end)
        result = await container.monitoring_logs.search(
            organization_id=principal.organization_id,
            project_id=project_id,
            projects=container.projects,
            pipelines=container.pipelines,
            start=start_at,
            end=end_at,
            limit=limit,
            cursor=cursor,
            environment=_environment(environment),
            component_id=component_id,
            text=text,
            severity=severity,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    request.state.authorized_project_id = project_id
    return result

