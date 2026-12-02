"""Fail-closed authentication and tenant authorization dependencies."""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException, Request, status

from app.auth.models import ActorType, AuthenticatedPrincipal
from app.auth.permissions import Permission, has_permission
from app.auth.sessions import SessionStore, digest_session_token, verify_csrf_token
from app.core.container import ApplicationContainer
from app.core.dependencies import get_container
from app.domain.pipelines.models import Pipeline, PipelineConfigVersion
from app.domain.projects.models import Project
from app.domain.runs.models import PipelineRun


async def get_authenticated_principal(request: Request) -> AuthenticatedPrincipal:
    """Resolve a server-side session; disabled auth never creates a bypass."""
    store: SessionStore | None = getattr(request.app.state, "auth_sessions", None)
    cookie_name: str = getattr(
        request.app.state, "auth_cookie_name", "__Host-orvion_session"
    )
    session_token = request.cookies.get(cookie_name)
    if store is None or not session_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Session"},
        )
    session = await store.get_by_token_digest(digest_session_token(session_token))
    now = datetime.now(UTC)
    if session is None or session.revoked_at is not None or session.expires_at <= now:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Session"},
        )
    if request.method not in {"GET", "HEAD", "OPTIONS"} and not verify_csrf_token(
        request.headers.get("X-CSRF-Token", ""), session.csrf_digest
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="CSRF validation failed",
        )
    request.state.authenticated_principal = session.principal
    return session.principal


async def require_active_membership(
    principal: Annotated[AuthenticatedPrincipal, Depends(get_authenticated_principal)],
) -> AuthenticatedPrincipal:
    if (
        principal.actor_type is not ActorType.USER
        or principal.user_id is None
        or principal.organization_id is None
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Active organization membership required",
        )
    return principal


def require_permission(
    permission: Permission,
) -> Callable[..., AuthenticatedPrincipal]:
    async def dependency(
        request: Request,
        principal: Annotated[
            AuthenticatedPrincipal, Depends(require_active_membership)
        ],
        container: Annotated[ApplicationContainer, Depends(get_container)],
    ) -> AuthenticatedPrincipal:
        if not has_permission(
            principal,
            permission,
            organization_id=principal.organization_id,
        ):
            from app.auth.scoped_access import AccessConflict, ScopedAccessService
            from app.core.exceptions import EntityNotFoundError
            from app.db.session import SessionFactory

            path = request.path_params
            project_id = path.get("project_id")
            pipeline_id = path.get("pipeline_id")
            run_id = path.get("run_id")
            try:
                if run_id:
                    run = container.pipeline_runs.get(UUID(str(run_id)))
                    if pipeline_id and str(pipeline_id) != str(run.pipeline_id):
                        raise AccessConflict("Run and pipeline scope mismatch")
                    pipeline_id = run.pipeline_id
                if pipeline_id:
                    pipeline = container.pipelines.get(UUID(str(pipeline_id)))
                    if project_id and str(project_id) != str(pipeline.project_id):
                        raise AccessConflict("Pipeline and project scope mismatch")
                    project_id = pipeline.project_id
                granted = ScopedAccessService(SessionFactory).effective(
                    principal,
                    project=str(project_id) if project_id else None,
                    component=str(path["component_id"])
                    if path.get("component_id") and project_id else None,
                    environment=str(path["environment"])
                    if path.get("environment") else None,
                )
            except (AccessConflict, EntityNotFoundError, ValueError):
                granted = frozenset()
            if permission.value not in granted:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Insufficient permission",
                )
        return principal

    return dependency


require_project_read = require_permission(Permission.PROJECT_READ)
require_project_write = require_permission(Permission.PROJECT_WRITE)
require_pipeline_read = require_permission(Permission.PIPELINE_READ)
require_pipeline_write = require_permission(Permission.PIPELINE_WRITE)
require_pipeline_execute = require_permission(Permission.PIPELINE_EXECUTE)
require_run_read = require_permission(Permission.RUN_READ)
require_log_read = require_permission(Permission.LOG_READ)
require_artifact_read = require_permission(Permission.ARTIFACT_READ)
require_cloud_read = require_permission(Permission.CLOUD_READ)
require_cloud_manage = require_permission(Permission.CLOUD_MANAGE)
require_security_manage = require_permission(Permission.SECURITY_MANAGE)
require_governance_read = require_permission(Permission.GOVERNANCE_READ)
require_governance_manage = require_permission(Permission.GOVERNANCE_MANAGE)
require_approval_decide = require_permission(Permission.APPROVAL_DECIDE)


def get_authorized_project(
    project_id: UUID,
    request: Request,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_project_read)],
    container: Annotated[ApplicationContainer, Depends(get_container)],
) -> Project:
    """Return 404 for absent, foreign-tenant, and legacy unowned projects."""
    project = container.projects.get_for_organization(
        project_id, principal.organization_id
    )
    request.state.authorized_project_id = project.id
    return project


def get_authorized_project_write(
    project_id: UUID,
    request: Request,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_project_write)],
    container: Annotated[ApplicationContainer, Depends(get_container)],
) -> Project:
    project = container.projects.get_for_organization(
        project_id, principal.organization_id
    )
    request.state.authorized_project_id = project.id
    return project


def load_authorized_pipeline(
    pipeline_id: UUID,
    principal: AuthenticatedPrincipal,
    container: ApplicationContainer,
) -> Pipeline:
    """Resolve pipeline ownership through its project without leaking tenancy."""
    pipeline = container.pipelines.get(pipeline_id)
    container.projects.get_for_organization(
        pipeline.project_id, principal.organization_id
    )
    return pipeline


def get_authorized_pipeline(
    pipeline_id: UUID,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_pipeline_read)],
    container: Annotated[ApplicationContainer, Depends(get_container)],
) -> Pipeline:
    return load_authorized_pipeline(pipeline_id, principal, container)


def get_authorized_pipeline_write(
    pipeline_id: UUID,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_pipeline_write)],
    container: Annotated[ApplicationContainer, Depends(get_container)],
) -> Pipeline:
    return load_authorized_pipeline(pipeline_id, principal, container)


def get_authorized_pipeline_execute(
    pipeline_id: UUID,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_pipeline_execute)],
    container: Annotated[ApplicationContainer, Depends(get_container)],
) -> Pipeline:
    return load_authorized_pipeline(pipeline_id, principal, container)


def get_authorized_pipeline_run_read(
    pipeline_id: UUID,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_run_read)],
    container: Annotated[ApplicationContainer, Depends(get_container)],
) -> Pipeline:
    return load_authorized_pipeline(pipeline_id, principal, container)


def get_authorized_config_version(
    config_version_id: UUID,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_pipeline_read)],
    container: Annotated[ApplicationContainer, Depends(get_container)],
) -> PipelineConfigVersion:
    config = container.pipeline_configs.get(config_version_id)
    load_authorized_pipeline(config.pipeline_id, principal, container)
    return config


def load_authorized_run(
    run_id: UUID,
    principal: AuthenticatedPrincipal,
    container: ApplicationContainer,
) -> PipelineRun:
    run = container.pipeline_runs.get(run_id)
    load_authorized_pipeline(run.pipeline_id, principal, container)
    return run


def get_authorized_run(
    run_id: UUID,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_run_read)],
    container: Annotated[ApplicationContainer, Depends(get_container)],
) -> PipelineRun:
    return load_authorized_run(run_id, principal, container)


def get_authorized_run_logs(
    run_id: UUID,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_log_read)],
    container: Annotated[ApplicationContainer, Depends(get_container)],
) -> PipelineRun:
    return load_authorized_run(run_id, principal, container)


def get_authorized_run_execution(
    run_id: UUID,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_pipeline_execute)],
    container: Annotated[ApplicationContainer, Depends(get_container)],
) -> PipelineRun:
    return load_authorized_run(run_id, principal, container)


def get_authorized_run_artifacts(
    run_id: UUID,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_artifact_read)],
    container: Annotated[ApplicationContainer, Depends(get_container)],
) -> PipelineRun:
    return load_authorized_run(run_id, principal, container)
