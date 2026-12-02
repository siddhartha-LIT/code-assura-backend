"""Tenant-scoped teams and grants. Existing membership roles remain authoritative."""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, sessionmaker

from app.auth.errors import AccessDenied
from app.auth.models import AuthenticatedPrincipal
from app.auth.permissions import Permission, effective_permissions, has_permission
from app.core.observability import CORRELATION_ID
from app.models.component import PipelineComponentModel
from app.models.identity import (
    AccessGrantModel,
    AuditEventModel,
    OrganizationMembershipModel,
    OrganizationModel,
    RoleDefinitionModel,
    TeamMembershipModel,
    TeamModel,
)
from app.models.pipeline import PipelineModel
from app.models.project import ProjectModel


class AccessConflict(ValueError):
    """Invalid scope, assignment, or lifecycle transition."""


class ScopedAccessService:
    def __init__(self, sessions: sessionmaker[Session]):
        self.sessions = sessions

    @staticmethod
    def _actor(session: Session, principal: AuthenticatedPrincipal, org: UUID):
        if principal.organization_id != org or principal.user_id is None:
            raise AccessDenied("Active organization membership required")
        actor = session.scalar(
            select(OrganizationMembershipModel).where(
                OrganizationMembershipModel.organization_id == org,
                OrganizationMembershipModel.user_id == principal.user_id,
                OrganizationMembershipModel.status == "active",
            )
        )
        if actor is None:
            raise AccessDenied("Active organization membership required")
        if (
            session.scalar(
                select(OrganizationModel.id).where(
                    OrganizationModel.id == org,
                    OrganizationModel.status == "active",
                )
            )
            is None
        ):
            raise AccessDenied("Active organization required")
        return actor

    @staticmethod
    def _audit(
        session: Session, actor: OrganizationMembershipModel, action: str, target: UUID
    ):
        session.add(
            AuditEventModel(
                organization_id=actor.organization_id,
                actor_type="user",
                actor_membership_id=actor.id,
                actor_user_id=actor.user_id,
                action=action,
                resource_type="access_control",
                resource_id=str(target),
                decision="allowed",
                sanitized_metadata={},
                correlation_id=CORRELATION_ID.get() or None,
            )
        )

    @staticmethod
    def _scope(session: Session, org: UUID, project: str | None, component: str | None):
        if component and not project:
            raise AccessConflict("Component scope requires project scope")
        if project:
            owned = session.scalar(
                select(ProjectModel.id).where(
                    ProjectModel.id == project,
                    ProjectModel.organization_id == org,
                )
            )
            if owned is None:
                raise AccessConflict("Project is unavailable")
        if component:
            owned_component = session.scalar(
                select(PipelineComponentModel.id)
                .join(
                    PipelineModel,
                    PipelineModel.id == PipelineComponentModel.pipeline_id,
                )
                .where(
                    PipelineComponentModel.id == component,
                    PipelineModel.project_id == project,
                )
            )
            if owned_component is None:
                raise AccessConflict("Component is unavailable")

    @staticmethod
    def _matches(
        grant: AccessGrantModel,
        project: str | None,
        component: str | None,
        environment: str | None,
    ) -> bool:
        return (
            (grant.project_id is None or grant.project_id == project)
            and (grant.component_id is None or grant.component_id == component)
            and (grant.environment is None or grant.environment == environment)
        )

    @classmethod
    def _effective(
        cls,
        session: Session,
        principal: AuthenticatedPrincipal,
        project: str | None,
        component: str | None,
        environment: str | None,
    ) -> frozenset[str]:
        org = principal.organization_id
        if org is None or principal.user_id is None:
            return frozenset()
        cls._actor(session, principal, org)
        now = datetime.now(UTC)
        team_ids = (
            select(TeamMembershipModel.team_id)
            .join(TeamModel, TeamModel.id == TeamMembershipModel.team_id)
            .where(
                TeamMembershipModel.organization_id == org,
                TeamMembershipModel.user_id == principal.user_id,
                TeamMembershipModel.status == "active",
                TeamModel.status == "active",
            )
        )
        rows = session.scalars(
            select(AccessGrantModel).where(
                AccessGrantModel.organization_id == org,
                AccessGrantModel.revoked_at.is_(None),
                or_(
                    AccessGrantModel.expires_at.is_(None),
                    AccessGrantModel.expires_at > now,
                ),
                or_(
                    AccessGrantModel.user_id == principal.user_id,
                    AccessGrantModel.team_id.in_(team_ids),
                ),
            )
        ).all()
        permissions = set(effective_permissions(principal))
        for grant in rows:
            if not cls._matches(grant, project, component, environment):
                continue
            role = session.scalar(
                select(RoleDefinitionModel).where(
                    RoleDefinitionModel.id == grant.role_id,
                    RoleDefinitionModel.organization_id == org,
                    RoleDefinitionModel.status == "active",
                )
            )
            if role:
                permissions.update(role.permissions)
        return frozenset(permissions)

    def effective(
        self,
        principal: AuthenticatedPrincipal,
        *,
        project: str | None = None,
        component: str | None = None,
        environment: str | None = None,
    ) -> frozenset[str]:
        with self.sessions() as session:
            self._scope(session, principal.organization_id, project, component)
            return self._effective(
                session,
                principal,
                project,
                component,
                environment.strip().lower() if environment else None,
            )

    def create_team(self, principal: AuthenticatedPrincipal, name: str) -> TeamModel:
        org = principal.organization_id
        with self.sessions.begin() as session:
            actor = self._actor(session, principal, org)
            if not has_permission(
                principal, Permission.ORGANIZATION_ADMIN, organization_id=org
            ):
                raise AccessDenied("Organization administration required")
            session.scalar(
                select(OrganizationModel)
                .where(OrganizationModel.id == org)
                .with_for_update()
            )
            if session.scalar(
                select(TeamModel.id).where(
                    TeamModel.organization_id == org, TeamModel.name == name
                )
            ):
                raise AccessConflict("Team already exists")
            row = TeamModel(organization_id=org, name=name)
            session.add(row)
            session.flush()
            self._audit(session, actor, "team.created", row.id)
            session.expunge(row)
            return row

    def create_role(
        self,
        principal: AuthenticatedPrincipal,
        key: str,
        permissions: list[str],
        description: str = "",
    ) -> RoleDefinitionModel:
        org = principal.organization_id
        requested = frozenset(permissions)
        allowed = {item.value for item in Permission}
        if not requested or not requested <= allowed:
            raise AccessConflict("Unknown or empty permissions")
        if requested & {
            Permission.ORGANIZATION_ADMIN.value,
            Permission.MEMBERSHIP_MANAGE.value,
        }:
            raise AccessConflict(
                "Organization authority cannot be delegated by custom role"
            )
        with self.sessions.begin() as session:
            actor = self._actor(session, principal, org)
            if not has_permission(
                principal, Permission.ORGANIZATION_ADMIN, organization_id=org
            ):
                raise AccessDenied("Organization administration required")
            definable = set(effective_permissions(principal))
            if has_permission(
                principal, Permission.ORGANIZATION_ADMIN, organization_id=org
            ):
                definable.add(Permission.DEPLOY_PROD.value)
            if not requested <= definable:
                raise AccessDenied(
                    "Cannot define permissions beyond your own authority"
                )
            session.scalar(
                select(OrganizationModel)
                .where(OrganizationModel.id == org)
                .with_for_update()
            )
            if session.scalar(
                select(RoleDefinitionModel.id).where(
                    RoleDefinitionModel.organization_id == org,
                    RoleDefinitionModel.key == key,
                )
            ):
                raise AccessConflict(
                    "Role already exists; role permissions are immutable"
                )
            row = RoleDefinitionModel(
                organization_id=org,
                key=key,
                description=description,
                permissions=sorted(requested),
            )
            session.add(row)
            session.flush()
            self._audit(session, actor, "role.created", row.id)
            session.expunge(row)
            return row

    def set_team_member(
        self,
        principal: AuthenticatedPrincipal,
        team_id: UUID,
        user_id: UUID,
        *,
        active: bool,
    ) -> None:
        org = principal.organization_id
        with self.sessions.begin() as session:
            actor = self._actor(session, principal, org)
            if not has_permission(
                principal, Permission.ORGANIZATION_ADMIN, organization_id=org
            ):
                raise AccessDenied("Organization administration required")
            session.scalar(
                select(OrganizationModel)
                .where(OrganizationModel.id == org)
                .with_for_update()
            )
            team = session.scalar(
                select(TeamModel).where(
                    TeamModel.id == team_id,
                    TeamModel.organization_id == org,
                    TeamModel.status == "active",
                )
            )
            if team is None:
                raise AccessConflict("Team unavailable")
            member = session.scalar(
                select(OrganizationMembershipModel).where(
                    OrganizationMembershipModel.organization_id == org,
                    OrganizationMembershipModel.user_id == user_id,
                    OrganizationMembershipModel.status == "active",
                )
            )
            if member is None:
                raise AccessConflict("User is not an active organization member")
            row = session.scalar(
                select(TeamMembershipModel).where(
                    TeamMembershipModel.team_id == team_id,
                    TeamMembershipModel.user_id == user_id,
                )
            )
            target_status = "active" if active else "revoked"
            if row is None:
                if not active:
                    return
                row = TeamMembershipModel(
                    team_id=team_id,
                    organization_id=org,
                    user_id=user_id,
                    status=target_status,
                )
                session.add(row)
                session.flush()
            elif row.status == target_status:
                return
            else:
                row.status = target_status
            self._audit(
                session,
                actor,
                "team.member_added" if active else "team.member_removed",
                row.id,
            )

    def grant(
        self,
        principal: AuthenticatedPrincipal,
        *,
        role_id: UUID,
        user_id: UUID | None = None,
        team_id: UUID | None = None,
        project: str | None = None,
        component: str | None = None,
        environment: str | None = None,
        expires_at: datetime | None = None,
    ) -> AccessGrantModel:
        org = principal.organization_id
        environment = environment.strip().lower() if environment else None
        if (user_id is None) == (team_id is None):
            raise AccessConflict("Exactly one user or team is required")
        if expires_at is not None and (
            expires_at.tzinfo is None or expires_at <= datetime.now(UTC)
        ):
            raise AccessConflict("Expiry must be a future aware timestamp")
        with self.sessions.begin() as session:
            actor = self._actor(session, principal, org)
            session.scalar(
                select(OrganizationModel)
                .where(OrganizationModel.id == org)
                .with_for_update()
            )
            self._scope(session, org, project, component)
            role = session.scalar(
                select(RoleDefinitionModel).where(
                    RoleDefinitionModel.id == role_id,
                    RoleDefinitionModel.organization_id == org,
                    RoleDefinitionModel.status == "active",
                )
            )
            if role is None:
                raise AccessConflict("Role unavailable")
            if Permission.DEPLOY_PROD.value in role.permissions and (
                environment != "prod" or project is None
            ):
                raise AccessConflict(
                    "PROD permission requires an explicit project and PROD environment"
                )
            if user_id is not None and not session.scalar(
                select(OrganizationMembershipModel.id).where(
                    OrganizationMembershipModel.organization_id == org,
                    OrganizationMembershipModel.user_id == user_id,
                    OrganizationMembershipModel.status == "active",
                )
            ):
                raise AccessConflict("User is not an active organization member")
            if team_id is not None and not session.scalar(
                select(TeamModel.id).where(
                    TeamModel.id == team_id,
                    TeamModel.organization_id == org,
                    TeamModel.status == "active",
                )
            ):
                raise AccessConflict("Team unavailable")
            actor_permissions = self._effective(
                session, principal, project, component, environment
            )
            if has_permission(
                principal, Permission.ORGANIZATION_ADMIN, organization_id=org
            ):
                actor_permissions = actor_permissions | {Permission.DEPLOY_PROD.value}
            if (
                Permission.ACCESS_MANAGE.value not in actor_permissions
                or not set(role.permissions) <= actor_permissions
            ):
                raise AccessDenied(
                    "Cannot grant permissions beyond delegated authority"
                )
            duplicate = session.scalar(
                select(AccessGrantModel.id).where(
                    AccessGrantModel.organization_id == org,
                    AccessGrantModel.user_id == user_id,
                    AccessGrantModel.team_id == team_id,
                    AccessGrantModel.role_id == role_id,
                    AccessGrantModel.project_id == project,
                    AccessGrantModel.component_id == component,
                    AccessGrantModel.environment == environment,
                    AccessGrantModel.revoked_at.is_(None),
                    or_(
                        AccessGrantModel.expires_at.is_(None),
                        AccessGrantModel.expires_at > datetime.now(UTC),
                    ),
                )
            )
            if duplicate is not None:
                raise AccessConflict("Equivalent active grant already exists")
            row = AccessGrantModel(
                organization_id=org,
                user_id=user_id,
                team_id=team_id,
                role_id=role_id,
                project_id=project,
                component_id=component,
                environment=environment,
                expires_at=expires_at,
                granted_by_membership_id=actor.id,
            )
            session.add(row)
            session.flush()
            self._audit(session, actor, "access.granted", row.id)
            session.expunge(row)
            return row

    def revoke(self, principal: AuthenticatedPrincipal, grant_id: UUID) -> None:
        org = principal.organization_id
        with self.sessions.begin() as session:
            actor = self._actor(session, principal, org)
            row = session.scalar(
                select(AccessGrantModel)
                .where(
                    AccessGrantModel.id == grant_id,
                    AccessGrantModel.organization_id == org,
                )
                .with_for_update()
            )
            if row is None:
                raise AccessConflict("Grant unavailable")
            scope = (row.project_id, row.component_id, row.environment)
            actor_permissions = self._effective(session, principal, *scope)
            if has_permission(
                principal, Permission.ORGANIZATION_ADMIN, organization_id=org
            ):
                actor_permissions = actor_permissions | {Permission.DEPLOY_PROD.value}
            role = session.get(RoleDefinitionModel, row.role_id)
            if (
                Permission.ACCESS_MANAGE.value not in actor_permissions
                or role is None
                or not set(role.permissions) <= actor_permissions
            ):
                raise AccessDenied("Access administration required")
            if row.revoked_at is None:
                row.revoked_at = datetime.now(UTC)
                self._audit(session, actor, "access.revoked", row.id)

    def prod_authorized(
        self,
        organization_id: UUID,
        user_id: UUID,
        project_id: str,
        component_ids: list[str],
    ) -> bool:
        """Require an explicit live PROD grant covering every selected component."""
        if not component_ids:
            return False
        with self.sessions() as session:
            membership = session.scalar(
                select(OrganizationMembershipModel.id).where(
                    OrganizationMembershipModel.organization_id == organization_id,
                    OrganizationMembershipModel.user_id == user_id,
                    OrganizationMembershipModel.status == "active",
                )
            )
            if membership is None:
                return False
            if (
                session.scalar(
                    select(OrganizationModel.id).where(
                        OrganizationModel.id == organization_id,
                        OrganizationModel.status == "active",
                    )
                )
                is None
            ):
                return False
            for component_id in component_ids:
                self._scope(session, organization_id, project_id, component_id)
            now = datetime.now(UTC)
            team_ids = (
                select(TeamMembershipModel.team_id)
                .join(TeamModel, TeamModel.id == TeamMembershipModel.team_id)
                .where(
                    TeamMembershipModel.organization_id == organization_id,
                    TeamMembershipModel.user_id == user_id,
                    TeamMembershipModel.status == "active",
                    TeamModel.status == "active",
                )
            )
            grants = session.scalars(
                select(AccessGrantModel).where(
                    AccessGrantModel.organization_id == organization_id,
                    AccessGrantModel.environment == "prod",
                    AccessGrantModel.revoked_at.is_(None),
                    or_(
                        AccessGrantModel.expires_at.is_(None),
                        AccessGrantModel.expires_at > now,
                    ),
                    or_(
                        AccessGrantModel.user_id == user_id,
                        AccessGrantModel.team_id.in_(team_ids),
                    ),
                )
            ).all()
            allowed = []
            for grant in grants:
                role = session.scalar(
                    select(RoleDefinitionModel).where(
                        RoleDefinitionModel.id == grant.role_id,
                        RoleDefinitionModel.organization_id == organization_id,
                        RoleDefinitionModel.status == "active",
                    )
                )
                if role and Permission.DEPLOY_PROD.value in role.permissions:
                    allowed.append(grant)
            return all(
                any(
                    self._matches(grant, project_id, component, "prod")
                    for grant in allowed
                )
                for component in component_ids
            )
