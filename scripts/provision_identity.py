"""Provision one tenant identity and explicitly approved legacy project owners.

The command is dry-run by default. ``--apply`` requires a verified OIDC issuer,
subject, approved role, and operator change ID. Projects are never inferred:
each approved project must be supplied with ``--project-id``.
"""

from __future__ import annotations

import argparse
import json
import re
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth.permissions import Role
from app.db.session import SessionFactory
from app.models.identity import (
    AuditEventModel,
    OrganizationMembershipModel,
    OrganizationModel,
    UserModel,
)
from app.models.pipeline import PipelineModel
from app.models.project import ProjectModel
from app.models.run import PipelineRunModel

DEFAULT_ORGANIZATION_NAME = "Orvion AI Internal"
DEFAULT_ORGANIZATION_SLUG = "orvion-ai-internal"
_SLUG_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--organization-name", default=DEFAULT_ORGANIZATION_NAME)
    parser.add_argument("--organization-slug", default=DEFAULT_ORGANIZATION_SLUG)
    parser.add_argument("--oidc-issuer")
    parser.add_argument("--oidc-subject")
    parser.add_argument("--role", choices=tuple(role.value for role in Role))
    parser.add_argument(
        "--project-id",
        action="append",
        default=[],
        help="Explicitly approved project UUID; repeat for each approved project.",
    )
    parser.add_argument("--change-id")
    return parser.parse_args(argv)


def validate_args(args: argparse.Namespace) -> tuple[str | None, list[str]]:
    args.organization_name = args.organization_name.strip()
    args.organization_slug = args.organization_slug.strip().lower()
    if not args.organization_name:
        raise ValueError("organization name must not be empty")
    if not _SLUG_PATTERN.fullmatch(args.organization_slug):
        raise ValueError("organization slug must be lowercase letters/digits/hyphens")

    identity_values = (args.oidc_issuer, args.oidc_subject, args.role)
    if any(identity_values) and not all(identity_values):
        raise ValueError("OIDC issuer, subject, and role must be supplied together")
    issuer: str | None = None
    if args.oidc_issuer:
        issuer = args.oidc_issuer.strip().rstrip("/")
        subject = args.oidc_subject.strip()
        parsed = urlparse(issuer)
        if parsed.scheme not in {"https", "http"} or not parsed.hostname:
            raise ValueError("OIDC issuer must be an absolute HTTP(S) issuer URL")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError(
                "OIDC issuer must not contain credentials, query, or fragment"
            )
        if not subject:
            raise ValueError("OIDC subject must not be empty")
        args.oidc_subject = subject

    project_ids: list[str] = []
    for raw_id in args.project_id:
        project_id = str(UUID(raw_id))
        if project_id in project_ids:
            raise ValueError(f"duplicate project approval: {project_id}")
        project_ids.append(project_id)

    if args.apply:
        if issuer is None:
            raise ValueError("--apply requires verified OIDC issuer, subject, and role")
        if not args.change_id or not args.change_id.strip():
            raise ValueError("--apply requires --change-id for audit correlation")
    return issuer, project_ids


def _audit(
    session: Session,
    *,
    organization_id: UUID,
    action: str,
    resource_type: str,
    resource_id: str,
    change_id: str,
    metadata: dict[str, object],
) -> None:
    session.add(
        AuditEventModel(
            organization_id=organization_id,
            actor_type="system",
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            decision="allowed",
            sanitized_metadata=metadata,
            correlation_id=change_id,
            occurred_at=datetime.now(UTC),
        )
    )


def provision(
    session: Session,
    *,
    args: argparse.Namespace,
    issuer: str | None,
    project_ids: list[str],
) -> dict[str, Any]:
    organization_statement = select(OrganizationModel).where(
        OrganizationModel.slug == args.organization_slug
    )
    if args.apply:
        organization_statement = organization_statement.with_for_update()
    organization = session.scalar(organization_statement)
    if organization and organization.display_name != args.organization_name:
        raise RuntimeError("organization slug already has a different display name")
    if organization and organization.status != "active":
        raise RuntimeError("organization exists but is not active")
    organization_action = "unchanged" if organization else "create"

    user = None
    membership = None
    user_action = "not_requested"
    membership_action = "not_requested"
    if issuer is not None:
        user_statement = select(UserModel).where(
            UserModel.oidc_issuer == issuer,
            UserModel.oidc_subject == args.oidc_subject,
        )
        if args.apply:
            user_statement = user_statement.with_for_update()
        user = session.scalar(user_statement)
        if user and user.status != "active":
            raise RuntimeError("verified OIDC user exists but is not active")
        user_action = "unchanged" if user else "create"
        if organization is not None and user is not None:
            membership_statement = select(OrganizationMembershipModel).where(
                OrganizationMembershipModel.organization_id == organization.id,
                OrganizationMembershipModel.user_id == user.id,
            )
            if args.apply:
                membership_statement = membership_statement.with_for_update()
            membership = session.scalar(membership_statement)
            if membership is not None and (
                membership.status != "active" or membership.role != args.role
            ):
                raise RuntimeError(
                    "existing membership conflicts with approved role/status"
                )
            membership_action = "unchanged" if membership else "create"
        else:
            membership_action = "create"

    project_rows: list[ProjectModel] = []
    if project_ids:
        project_statement = select(ProjectModel).where(ProjectModel.id.in_(project_ids))
        if args.apply:
            project_statement = project_statement.with_for_update()
        project_rows = list(session.scalars(project_statement))
        found = {project.id for project in project_rows}
        missing = sorted(set(project_ids) - found)
        if missing:
            raise RuntimeError(f"approved project IDs do not exist: {missing}")
        for project in project_rows:
            if organization is None and project.organization_id is not None:
                raise RuntimeError(f"project already has an owner: {project.id}")
            if (
                organization is not None
                and project.organization_id not in {None, organization.id}
            ):
                raise RuntimeError(f"project has conflicting ownership: {project.id}")
    project_actions = {
        project.id: (
            "unchanged"
            if organization is not None and project.organization_id == organization.id
            else "assign"
        )
        for project in project_rows
    }

    if args.apply:
        change_id = args.change_id.strip()
        if organization is None:
            organization = OrganizationModel(
                slug=args.organization_slug,
                display_name=args.organization_name,
                status="active",
            )
            session.add(organization)
            session.flush()
            _audit(
                session,
                organization_id=organization.id,
                action="organization.provision",
                resource_type="organization",
                resource_id=str(organization.id),
                change_id=change_id,
                metadata={"slug": organization.slug},
            )
        if user is None:
            user = UserModel(
                oidc_issuer=issuer,
                oidc_subject=args.oidc_subject,
                status="active",
            )
            session.add(user)
            session.flush()
            _audit(
                session,
                organization_id=organization.id,
                action="identity.user.provision",
                resource_type="user",
                resource_id=str(user.id),
                change_id=change_id,
                metadata={"issuer": issuer},
            )

        if membership is None:
            membership = OrganizationMembershipModel(
                organization_id=organization.id,
                user_id=user.id,
                role=args.role,
                status="active",
                invited_at=datetime.now(UTC),
            )
            session.add(membership)
            session.flush()
            membership_action = "create"
            _audit(
                session,
                organization_id=organization.id,
                action="organization.membership.provision",
                resource_type="organization_membership",
                resource_id=str(membership.id),
                change_id=change_id,
                metadata={"role": args.role, "status": "active"},
            )
        else:
            membership_action = "unchanged"

        for project in project_rows:
            if project.organization_id is None:
                project.organization_id = organization.id
                _audit(
                    session,
                    organization_id=organization.id,
                    action="project.assign_legacy_owner",
                    resource_type="project",
                    resource_id=project.id,
                    change_id=change_id,
                    metadata={"previous_organization_id": None},
                )
        session.flush()
    inventory = session.execute(
        select(
            ProjectModel.id,
            ProjectModel.name,
            ProjectModel.organization_id,
            select(func.count(PipelineModel.id))
            .where(PipelineModel.project_id == ProjectModel.id)
            .correlate(ProjectModel)
            .scalar_subquery()
            .label("pipeline_count"),
            select(func.count(PipelineRunModel.id))
            .select_from(PipelineRunModel)
            .join(PipelineModel, PipelineModel.id == PipelineRunModel.pipeline_id)
            .where(PipelineModel.project_id == ProjectModel.id)
            .correlate(ProjectModel)
            .scalar_subquery()
            .label("run_count"),
        ).order_by(ProjectModel.created_at, ProjectModel.id)
    ).all()
    return {
        "mode": "APPLY" if args.apply else "DRY_RUN",
        "organization": {
            "slug": args.organization_slug,
            "display_name": args.organization_name,
            "action": organization_action,
        },
        "identity": {
            "requested": issuer is not None,
            "issuer": issuer,
            "subject_supplied": args.oidc_subject is not None,
            "role": args.role,
            "user_action": user_action,
            "membership_action": membership_action,
        },
        "approved_project_ids": [str(project_id) for project_id in project_ids],
        "project_actions": project_actions,
        "inventory": [
            {
                "project_id": project_id,
                "name": name,
                "organization_id": str(owner) if owner else None,
                "pipeline_count": pipeline_count,
                "run_count": run_count,
            }
            for project_id, name, owner, pipeline_count, run_count in inventory
        ],
    }


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        issuer, project_ids = validate_args(args)
    except (ValueError, AttributeError) as exc:
        raise SystemExit(str(exc)) from exc

    with SessionFactory() as session:
        try:
            result = provision(
                session,
                args=args,
                issuer=issuer,
                project_ids=project_ids,
            )
            if args.apply:
                session.commit()
            else:
                session.rollback()
        except Exception:
            session.rollback()
            raise
    print(json.dumps(result, indent=2, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
