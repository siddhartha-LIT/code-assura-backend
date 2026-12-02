"""Persistent identity, tenant, session, service, and audit records."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, identity_schema_name


def _identity_table_args(*constraints: object) -> tuple[object, ...]:
    return (*constraints, {"schema": identity_schema_name})


_MEMBERSHIP_TABLE = (
    f"{identity_schema_name + '.' if identity_schema_name else ''}"
    "organization_memberships"
)
_SERVICE_PRINCIPAL_TABLE = (
    f"{identity_schema_name + '.' if identity_schema_name else ''}service_principals"
)
_TEAM_TABLE = f"{identity_schema_name + '.' if identity_schema_name else ''}teams"
_ROLE_DEFINITION_TABLE = (
    f"{identity_schema_name + '.' if identity_schema_name else ''}role_definitions"
)
_ORGANIZATION_TABLE = (
    f"{identity_schema_name + '.' if identity_schema_name else ''}organizations"
)


class OrganizationModel(Base):
    __tablename__ = "organizations"
    __table_args__ = _identity_table_args(
        UniqueConstraint("slug", name="uq_organizations_slug"),
        CheckConstraint(
            "status IN ('active', 'suspended', 'archived')",
            name="ck_organizations_status",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    slug: Mapped[str] = mapped_column(String(100), nullable=False)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="active", server_default="active"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class UserModel(Base):
    __tablename__ = "users"
    __table_args__ = _identity_table_args(
        UniqueConstraint("oidc_issuer", "oidc_subject", name="uq_users_oidc_identity"),
        CheckConstraint(
            "octet_length(oidc_issuer) + octet_length(oidc_subject) <= 2000",
            name="ck_users_oidc_identity_bytes",
        ),
        CheckConstraint(
            "status IN ('active', 'disabled', 'deleted')", name="ck_users_status"
        ),
        Index("ix_users_normalized_email", "normalized_email"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    oidc_issuer: Mapped[str] = mapped_column(String(1024), nullable=False)
    oidc_subject: Mapped[str] = mapped_column(String(255), nullable=False)
    normalized_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    display_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="active", server_default="active"
    )
    last_login_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class OrganizationMembershipModel(Base):
    __tablename__ = "organization_memberships"
    __table_args__ = _identity_table_args(
        UniqueConstraint(
            "organization_id", "user_id", name="uq_memberships_organization_user"
        ),
        UniqueConstraint(
            "id",
            "user_id",
            "organization_id",
            name="uq_memberships_session_identity",
        ),
        CheckConstraint(
            "role IN ('organization_owner', 'platform_admin', 'devops_engineer', "
            "'developer', 'security_engineer', 'auditor', 'approver')",
            name="ck_memberships_role",
        ),
        CheckConstraint(
            "status IN ('invited', 'active', 'suspended', 'revoked')",
            name="ck_memberships_status",
        ),
        Index("ix_memberships_user_status", "user_id", "status"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            OrganizationModel.id,
            name="fk_memberships_organization_id",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    user_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(UserModel.id, name="fk_memberships_user_id", ondelete="CASCADE"),
        nullable=False,
    )
    role: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="invited", server_default="invited"
    )
    invited_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class TeamModel(Base):
    __tablename__ = "teams"
    __table_args__ = _identity_table_args(
        UniqueConstraint("organization_id", "name", name="uq_teams_organization_name"),
        UniqueConstraint("id", "organization_id", name="uq_teams_identity"),
        CheckConstraint("status IN ('active', 'archived')", name="ck_teams_status"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey(OrganizationModel.id, ondelete="RESTRICT"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class TeamMembershipModel(Base):
    __tablename__ = "team_memberships"
    __table_args__ = _identity_table_args(
        UniqueConstraint("team_id", "user_id", name="uq_team_memberships_team_user"),
        ForeignKeyConstraint(
            ["team_id", "organization_id"],
            [f"{_TEAM_TABLE}.id", f"{_TEAM_TABLE}.organization_id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "status IN ('active', 'revoked')", name="ck_team_memberships_status"
        ),
        Index("ix_team_memberships_user_org", "user_id", "organization_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    team_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    organization_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    user_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey(UserModel.id, ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")


class RoleDefinitionModel(Base):
    __tablename__ = "role_definitions"
    __table_args__ = _identity_table_args(
        UniqueConstraint("organization_id", "key", name="uq_role_definitions_org_key"),
        UniqueConstraint("id", "organization_id", name="uq_role_definitions_identity"),
        ForeignKeyConstraint(
            ["organization_id"], [f"{_ORGANIZATION_TABLE}.id"]
        ),
        CheckConstraint(
            "status IN ('active', 'retired')", name="ck_role_definitions_status"
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    key: Mapped[str] = mapped_column(String(80), nullable=False)
    description: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    permissions: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class AccessGrantModel(Base):
    __tablename__ = "access_grants"
    __table_args__ = _identity_table_args(
        CheckConstraint(
            "(user_id IS NOT NULL AND team_id IS NULL) OR "
            "(user_id IS NULL AND team_id IS NOT NULL)",
            name="ck_access_grants_one_subject",
        ),
        ForeignKeyConstraint(
            ["team_id", "organization_id"],
            [f"{_TEAM_TABLE}.id", f"{_TEAM_TABLE}.organization_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["role_id", "organization_id"],
            [
                f"{_ROLE_DEFINITION_TABLE}.id",
                f"{_ROLE_DEFINITION_TABLE}.organization_id",
            ],
            ondelete="RESTRICT",
        ),
        Index("ix_access_grants_org_user", "organization_id", "user_id"),
        Index("ix_access_grants_org_team", "organization_id", "team_id"),
        Index("ix_access_grants_expiry", "expires_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey(OrganizationModel.id, ondelete="RESTRICT"), nullable=False
    )
    user_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey(UserModel.id, ondelete="RESTRICT")
    )
    team_id: Mapped[UUID | None] = mapped_column(Uuid)
    role_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    project_id: Mapped[str | None] = mapped_column(String(36))
    component_id: Mapped[str | None] = mapped_column(String(36))
    environment: Mapped[str | None] = mapped_column(String(120))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    granted_by_membership_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(OrganizationMembershipModel.id, ondelete="RESTRICT"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class OrganizationInvitationModel(Base):
    """Single-use, identity-bound invitation; the delivery secret is never stored."""

    __tablename__ = "organization_invitations"
    __table_args__ = _identity_table_args(
        UniqueConstraint("token_digest", name="uq_invitations_token_digest"),
        CheckConstraint(
            "status IN ('pending', 'accepted', 'revoked', 'expired')",
            name="ck_invitations_status",
        ),
        CheckConstraint("expires_at > created_at", name="ck_invitations_expiry"),
        Index("ix_invitations_org_status", "organization_id", "status"),
        Index("ix_invitations_expires", "expires_at"),
        Index(
            "uq_invitations_pending_identity",
            "organization_id",
            "bound_issuer",
            "bound_subject",
            unique=True,
            postgresql_where=text("status = 'pending'"),
            sqlite_where=text("status = 'pending'"),
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey(OrganizationModel.id, ondelete="RESTRICT"), nullable=False
    )
    normalized_email: Mapped[str] = mapped_column(String(320), nullable=False)
    bound_issuer: Mapped[str] = mapped_column(String(1024), nullable=False)
    bound_subject: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="pending"
    )
    token_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    invited_by_membership_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey(OrganizationMembershipModel.id, ondelete="RESTRICT"),
        nullable=True,
    )
    accepted_user_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey(UserModel.id, ondelete="RESTRICT"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuthSessionModel(Base):
    __tablename__ = "auth_sessions"
    __table_args__ = _identity_table_args(
        UniqueConstraint(
            "session_token_digest", name="uq_auth_sessions_session_token_digest"
        ),
        ForeignKeyConstraint(
            ["membership_id", "user_id", "organization_id"],
            [
                f"{_MEMBERSHIP_TABLE}.id",
                f"{_MEMBERSHIP_TABLE}.user_id",
                f"{_MEMBERSHIP_TABLE}.organization_id",
            ],
            name="fk_auth_sessions_membership_identity",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "expires_at > created_at", name="ck_auth_sessions_expiry_after_creation"
        ),
        Index("ix_auth_sessions_user_expires", "user_id", "expires_at"),
        Index("ix_auth_sessions_organization_expires", "organization_id", "expires_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    session_token_digest: Mapped[str] = mapped_column(String(128), nullable=False)
    membership_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    user_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    organization_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    csrf_digest: Mapped[str] = mapped_column(String(128), nullable=False)
    provider_token_envelope_ciphertext: Mapped[str | None] = mapped_column(
        Text, nullable=True
    )
    client_metadata: Mapped[dict[str, object]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class DemoPasswordCredentialModel(Base):
    """Temporary DEV-only password credential bound to an existing membership."""

    __tablename__ = "demo_password_credentials"
    __table_args__ = _identity_table_args(
        UniqueConstraint("normalized_username", name="uq_demo_credentials_username"),
        UniqueConstraint(
            "membership_id", name="uq_demo_credentials_membership"
        ),
        ForeignKeyConstraint(
            ["membership_id", "user_id", "organization_id"],
            [
                f"{_MEMBERSHIP_TABLE}.id",
                f"{_MEMBERSHIP_TABLE}.user_id",
                f"{_MEMBERSHIP_TABLE}.organization_id",
            ],
            name="fk_demo_credentials_membership_identity",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "expires_at > created_at", name="ck_demo_credentials_expiry"
        ),
        Index("ix_demo_credentials_expires", "expires_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    user_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    membership_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    normalized_username: Mapped[str] = mapped_column(String(320), nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_membership_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(OrganizationMembershipModel.id, ondelete="RESTRICT"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class OidcAuthorizationRequestModel(Base):
    """Short-lived, single-use OIDC state shared by all application replicas."""

    __tablename__ = "oidc_authorization_requests"
    __table_args__ = _identity_table_args(
        CheckConstraint(
            "expires_at > created_at",
            name="ck_oidc_authorization_requests_expiry_after_creation",
        ),
        Index("ix_oidc_authorization_requests_expires", "expires_at"),
    )

    state_digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    nonce: Mapped[str] = mapped_column(String(128), nullable=False)
    code_verifier: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class PendingIdentitySessionModel(Base):
    """Validated identity awaiting workspace selection or approval."""

    __tablename__ = "pending_identity_sessions"
    __table_args__ = _identity_table_args(
        CheckConstraint("expires_at > created_at", name="ck_pending_identity_expiry"),
        Index("ix_pending_identity_expires", "expires_at"),
    )

    token_digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    issuer: Mapped[str] = mapped_column(String(1024), nullable=False)
    subject: Mapped[str] = mapped_column(String(255), nullable=False)
    email: Mapped[str | None] = mapped_column(String(320))
    display_name: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class IdentityClaimModel(Base):
    """Administrator-reviewed, provider-verified first-sign-in identity request."""

    __tablename__ = "identity_claims"
    __table_args__ = _identity_table_args(
        CheckConstraint(
            "status IN ('pending', 'approved', 'rejected')",
            name="ck_identity_claim_status",
        ),
        Index("ix_identity_claims_org_status", "organization_id", "status"),
        Index("ix_identity_claims_identity", "issuer", "subject"),
        Index(
            "uq_identity_claims_pending",
            "organization_id",
            "issuer",
            "subject",
            unique=True,
            postgresql_where=text("status = 'pending'"),
            sqlite_where=text("status = 'pending'"),
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey(OrganizationModel.id), nullable=False
    )
    issuer: Mapped[str] = mapped_column(String(1024), nullable=False)
    subject: Mapped[str] = mapped_column(String(255), nullable=False)
    email: Mapped[str | None] = mapped_column(String(320))
    display_name: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuthThrottleBucketModel(Base):
    """Shared fixed-window authentication throttle without client identifiers."""

    __tablename__ = "auth_throttle_buckets"
    __table_args__ = _identity_table_args(
        CheckConstraint("request_count > 0", name="ck_auth_throttle_count_positive"),
        CheckConstraint(
            "window_expires_at > window_started_at",
            name="ck_auth_throttle_window_valid",
        ),
        Index("ix_auth_throttle_expires", "window_expires_at"),
    )

    bucket_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    request_count: Mapped[int] = mapped_column(nullable=False)
    window_started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    window_expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class ServicePrincipalModel(Base):
    __tablename__ = "service_principals"
    __table_args__ = _identity_table_args(
        UniqueConstraint(
            "organization_id", "name", name="uq_service_principals_organization_name"
        ),
        UniqueConstraint(
            "id",
            "organization_id",
            name="uq_service_principals_audit_identity",
        ),
        CheckConstraint(
            "status IN ('active', 'disabled', 'revoked')",
            name="ck_service_principals_status",
        ),
        CheckConstraint(
            "((workload_issuer IS NULL) = (workload_subject IS NULL))",
            name="ck_service_principals_workload_identity_pair",
        ),
        CheckConstraint(
            "credential_digest IS NOT NULL OR workload_issuer IS NOT NULL",
            name="ck_service_principals_auth_method",
        ),
        Index(
            "uq_service_principals_workload_identity",
            "workload_issuer",
            "workload_subject",
            unique=True,
            postgresql_where=text(
                "workload_issuer IS NOT NULL AND workload_subject IS NOT NULL"
            ),
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            OrganizationModel.id,
            name="fk_service_principals_organization_id",
            ondelete="CASCADE",
        ),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="active", server_default="active"
    )
    credential_digest: Mapped[str | None] = mapped_column(String(128), nullable=True)
    workload_issuer: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    workload_subject: Mapped[str | None] = mapped_column(String(255), nullable=True)
    allowed_scopes: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    rotated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class AuditEventModel(Base):
    __tablename__ = "audit_events"
    __table_args__ = _identity_table_args(
        CheckConstraint(
            "actor_type IN ('user', 'service', 'webhook', 'system')",
            name="ck_audit_events_actor_type",
        ),
        CheckConstraint(
            "decision IN ('allowed', 'denied', 'error')",
            name="ck_audit_events_decision",
        ),
        CheckConstraint(
            "(actor_type = 'user' AND actor_membership_id IS NOT NULL AND "
            "actor_user_id IS NOT NULL AND actor_service_principal_id IS NULL) OR "
            "(actor_type IN ('service', 'webhook') AND actor_membership_id IS NULL "
            "AND actor_user_id IS NULL AND actor_service_principal_id IS NOT NULL) OR "
            "(actor_type = 'system' AND actor_membership_id IS NULL AND "
            "actor_user_id IS NULL AND actor_service_principal_id IS NULL)",
            name="ck_audit_events_actor_reference",
        ),
        ForeignKeyConstraint(
            ["actor_membership_id", "actor_user_id", "organization_id"],
            [
                f"{_MEMBERSHIP_TABLE}.id",
                f"{_MEMBERSHIP_TABLE}.user_id",
                f"{_MEMBERSHIP_TABLE}.organization_id",
            ],
            name="fk_audit_events_user_membership_identity",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["actor_service_principal_id", "organization_id"],
            [
                f"{_SERVICE_PRINCIPAL_TABLE}.id",
                f"{_SERVICE_PRINCIPAL_TABLE}.organization_id",
            ],
            name="fk_audit_events_service_identity",
            ondelete="RESTRICT",
        ),
        Index("ix_audit_events_organization_time", "organization_id", "occurred_at"),
        Index(
            "ix_audit_events_resource",
            "organization_id",
            "resource_type",
            "resource_id",
        ),
        Index("ix_audit_events_correlation_id", "correlation_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            OrganizationModel.id,
            name="fk_audit_events_organization_id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    actor_type: Mapped[str] = mapped_column(String(20), nullable=False)
    actor_membership_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    actor_user_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    actor_service_principal_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    action: Mapped[str] = mapped_column(String(255), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(100), nullable=False)
    resource_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    decision: Mapped[str] = mapped_column(String(20), nullable=False)
    sanitized_metadata: Mapped[dict[str, object]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    correlation_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
