"""Create one expiring DEV demo account without accepting passwords on the CLI."""

import argparse
import getpass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import select

from app.auth.demo import hash_demo_password, normalize_demo_username
from app.core.config import settings
from app.core.observability import CORRELATION_ID
from app.db.session import SessionFactory
from app.models.identity import (
    AccessGrantModel,
    AuditEventModel,
    DemoPasswordCredentialModel,
    OrganizationMembershipModel,
    OrganizationModel,
    RoleDefinitionModel,
    UserModel,
)
from app.models.project import ProjectModel

_DEMO_ROLES = {
    "devops_engineer",
    "developer",
    "security_engineer",
    "auditor",
    "approver",
}


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--organization-slug", required=True)
    parser.add_argument("--created-by-membership-id", type=UUID, required=True)
    parser.add_argument("--username", required=True)
    parser.add_argument("--email", required=True)
    parser.add_argument("--display-name", required=True)
    parser.add_argument("--role", choices=sorted(_DEMO_ROLES), required=True)
    parser.add_argument("--expires-hours", type=int, default=24)
    parser.add_argument("--project-id", type=UUID)
    parser.add_argument("--project-role-key")
    parser.add_argument("--environment")
    return parser.parse_args()


def main() -> None:
    args = _arguments()
    if settings.deployment_environment.strip().casefold() in {"prod", "production"}:
        raise SystemExit("Demo users are prohibited in production")
    if not 1 <= args.expires_hours <= 168:
        raise SystemExit("--expires-hours must be between 1 and 168")
    if bool(args.project_id) != bool(args.project_role_key):
        raise SystemExit(
            "--project-id and --project-role-key must be supplied together"
        )
    username = normalize_demo_username(args.username)
    email = args.email.strip().casefold()
    if "@" not in email or len(email) > 320:
        raise SystemExit("A valid demo email address is required")
    password = getpass.getpass("Demo password: ")
    confirmation = getpass.getpass("Confirm demo password: ")
    if password != confirmation:
        raise SystemExit("Passwords do not match")
    password_hash = hash_demo_password(password)
    now = datetime.now(UTC)
    expires_at = now + timedelta(hours=args.expires_hours)

    with SessionFactory.begin() as database:
        organization = database.scalar(
            select(OrganizationModel).where(
                OrganizationModel.slug == args.organization_slug,
                OrganizationModel.status == "active",
            )
        )
        if organization is None:
            raise SystemExit("Active organization not found")
        actor = database.scalar(
            select(OrganizationMembershipModel).where(
                OrganizationMembershipModel.id == args.created_by_membership_id,
                OrganizationMembershipModel.organization_id == organization.id,
                OrganizationMembershipModel.status == "active",
                OrganizationMembershipModel.role == "organization_owner",
            )
        )
        if actor is None:
            raise SystemExit("An active organization owner must authorize creation")
        if database.scalar(
            select(DemoPasswordCredentialModel.id).where(
                DemoPasswordCredentialModel.normalized_username == username
            )
        ):
            raise SystemExit("Demo username already exists")
        if database.scalar(
            select(UserModel.id).where(UserModel.normalized_email == email)
        ):
            raise SystemExit("Email already belongs to an existing identity")

        user = UserModel(
            id=uuid4(),
            oidc_issuer="urn:codeassura:demo-auth",
            oidc_subject=str(uuid4()),
            normalized_email=email,
            display_name=args.display_name.strip(),
            status="active",
        )
        membership = OrganizationMembershipModel(
            id=uuid4(),
            organization_id=organization.id,
            user_id=user.id,
            role=args.role,
            status="active",
        )
        credential = DemoPasswordCredentialModel(
            id=uuid4(),
            organization_id=organization.id,
            user_id=user.id,
            membership_id=membership.id,
            normalized_username=username,
            password_hash=password_hash,
            expires_at=expires_at,
            created_by_membership_id=actor.id,
        )
        database.add(user)
        database.flush()
        database.add(membership)
        database.flush()
        database.add(credential)
        database.flush()

        if args.project_id:
            if database.scalar(
                select(ProjectModel.id).where(
                    ProjectModel.id == args.project_id,
                    ProjectModel.organization_id == organization.id,
                )
            ) is None:
                raise SystemExit("Project does not belong to the organization")
            role = database.scalar(
                select(RoleDefinitionModel).where(
                    RoleDefinitionModel.organization_id == organization.id,
                    RoleDefinitionModel.key == args.project_role_key,
                    RoleDefinitionModel.status == "active",
                )
            )
            if role is None:
                raise SystemExit("Active scoped role not found")
            environment = (
                args.environment.strip().casefold() if args.environment else None
            )
            if "deployment:prod" in role.permissions and environment != "prod":
                raise SystemExit("PROD permission requires --environment prod")
            database.add(
                AccessGrantModel(
                    organization_id=organization.id,
                    user_id=user.id,
                    team_id=None,
                    role_id=role.id,
                    project_id=args.project_id,
                    component_id=None,
                    environment=environment,
                    expires_at=expires_at,
                    granted_by_membership_id=actor.id,
                )
            )

        database.add(
            AuditEventModel(
                organization_id=organization.id,
                actor_type="user",
                actor_membership_id=actor.id,
                actor_user_id=actor.user_id,
                action="auth.demo.user_created",
                resource_type="demo_password_credential",
                resource_id=str(credential.id),
                decision="allowed",
                sanitized_metadata={
                    "role": args.role,
                    "expires_at": expires_at.isoformat(),
                    "project_id": args.project_id,
                },
                correlation_id=CORRELATION_ID.get() or None,
            )
        )
    print(f"Created expiring demo account {username!r} successfully")


if __name__ == "__main__":
    main()
