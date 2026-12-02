"""Initial deny-by-default role and permission vocabulary."""

from enum import StrEnum

from app.auth.models import AuthenticatedPrincipal


class Permission(StrEnum):
    ORGANIZATION_ADMIN = "organization:admin"
    ACCESS_MANAGE = "access:manage"
    MEMBERSHIP_MANAGE = "membership:manage"
    PROJECT_READ = "project:read"
    PROJECT_WRITE = "project:write"
    PIPELINE_READ = "pipeline:read"
    PIPELINE_WRITE = "pipeline:write"
    PIPELINE_EXECUTE = "pipeline:execute"
    RUN_READ = "run:read"
    LOG_READ = "log:read"
    ARTIFACT_READ = "artifact:read"
    SECURITY_READ = "security:read"
    SECURITY_MANAGE = "security:manage"
    GOVERNANCE_READ = "governance:read"
    GOVERNANCE_MANAGE = "governance:manage"
    APPROVAL_DECIDE = "approval:decide"
    AUDIT_READ = "audit:read"
    QA_READ = "qa:read"
    QA_MANAGE = "qa:manage"
    CLOUD_READ = "cloud:read"
    CLOUD_MANAGE = "cloud:manage"
    DEPLOY_PROD = "deployment:prod"


class Role(StrEnum):
    ORGANIZATION_OWNER = "organization_owner"
    PLATFORM_ADMIN = "platform_admin"
    DEVOPS_ENGINEER = "devops_engineer"
    DEVELOPER = "developer"
    SECURITY_ENGINEER = "security_engineer"
    AUDITOR = "auditor"
    APPROVER = "approver"


ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    # Production traffic changes require a separate explicit scoped grant.
    Role.ORGANIZATION_OWNER: frozenset(
        permission
        for permission in Permission
        if permission is not Permission.DEPLOY_PROD
    ),
    # Platform administration does not grant tenant data access by default.
    Role.PLATFORM_ADMIN: frozenset(),
    Role.DEVOPS_ENGINEER: frozenset(
        {
            Permission.PROJECT_READ,
            Permission.PROJECT_WRITE,
            Permission.PIPELINE_READ,
            Permission.PIPELINE_WRITE,
            Permission.PIPELINE_EXECUTE,
            Permission.RUN_READ,
            Permission.LOG_READ,
            Permission.ARTIFACT_READ,
            Permission.CLOUD_READ,
            Permission.CLOUD_MANAGE,
            Permission.GOVERNANCE_READ,
        }
    ),
    Role.DEVELOPER: frozenset(
        {
            Permission.PROJECT_READ,
            Permission.PIPELINE_READ,
            Permission.RUN_READ,
            Permission.LOG_READ,
            Permission.ARTIFACT_READ,
            Permission.CLOUD_READ,
            Permission.GOVERNANCE_READ,
        }
    ),
    Role.SECURITY_ENGINEER: frozenset(
        {
            Permission.PROJECT_READ,
            Permission.PIPELINE_READ,
            Permission.RUN_READ,
            Permission.LOG_READ,
            Permission.ARTIFACT_READ,
            Permission.SECURITY_READ,
            Permission.SECURITY_MANAGE,
            Permission.GOVERNANCE_READ,
            Permission.GOVERNANCE_MANAGE,
        }
    ),
    Role.AUDITOR: frozenset(
        {
            Permission.PROJECT_READ,
            Permission.PIPELINE_READ,
            Permission.RUN_READ,
            Permission.LOG_READ,
            Permission.ARTIFACT_READ,
            Permission.SECURITY_READ,
            Permission.AUDIT_READ,
            Permission.GOVERNANCE_READ,
        }
    ),
    Role.APPROVER: frozenset(
        {
            Permission.PROJECT_READ,
            Permission.PIPELINE_READ,
            Permission.RUN_READ,
            Permission.SECURITY_READ,
            Permission.APPROVAL_DECIDE,
            Permission.GOVERNANCE_READ,
        }
    ),
}


def effective_permissions(principal: AuthenticatedPrincipal) -> frozenset[str]:
    granted = set(principal.permissions)
    for role_name in principal.roles:
        try:
            role = Role(role_name)
        except ValueError:
            continue
        granted.update(permission.value for permission in ROLE_PERMISSIONS[role])
    return frozenset(granted)


def has_permission(
    principal: AuthenticatedPrincipal,
    permission: Permission,
    *,
    organization_id: object,
) -> bool:
    """Authorize only inside the principal's verified tenant context."""
    return (
        principal.organization_id is not None
        and principal.organization_id == organization_id
        and permission.value in effective_permissions(principal)
    )
