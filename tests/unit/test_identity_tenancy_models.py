from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import CheckConstraint, ForeignKeyConstraint, UniqueConstraint

from app.db.base import Base
from app.models import (
    AuditEventModel,
    AuthSessionModel,
    OrganizationMembershipModel,
    ProjectModel,
    ServicePrincipalModel,
    UserModel,
)


def _constraint_names(model: type) -> set[str | None]:
    return {constraint.name for constraint in model.__table__.constraints}


def _constraint(model: type, name: str) -> object:
    return next(item for item in model.__table__.constraints if item.name == name)


def test_oidc_issuer_and_subject_are_the_permanent_unique_identity() -> None:
    table = UserModel.__table__
    identity_constraint = next(
        constraint
        for constraint in table.constraints
        if isinstance(constraint, UniqueConstraint)
        and constraint.name == "uq_users_oidc_identity"
    )
    assert [column.name for column in identity_constraint.columns] == [
        "oidc_issuer",
        "oidc_subject",
    ]
    assert not table.c.normalized_email.unique
    length_constraint = _constraint(UserModel, "ck_users_oidc_identity_bytes")
    assert isinstance(length_constraint, CheckConstraint)
    assert "octet_length(oidc_issuer)" in str(length_constraint.sqltext)
    assert "octet_length(oidc_subject)" in str(length_constraint.sqltext)
    assert "<= 2000" in str(length_constraint.sqltext)


def test_sessions_store_only_digests_or_encrypted_token_envelopes() -> None:
    columns = set(AuthSessionModel.__table__.c.keys())
    assert {"session_token_digest", "csrf_digest"} <= columns
    assert "provider_token_envelope_ciphertext" in columns
    assert not (
        {"access_token", "refresh_token", "id_token", "session_token"} & columns
    )
    assert "fk_auth_sessions_membership_identity" in _constraint_names(AuthSessionModel)


def test_project_ownership_is_nullable_and_descendants_inherit_it() -> None:
    organization_id = ProjectModel.__table__.c.organization_id
    assert organization_id.nullable
    assert next(iter(organization_id.foreign_keys)).target_fullname.endswith(
        "organizations.id"
    )
    for table_name in ("pipelines", "pipeline_runs", "step_log_entries"):
        assert (
            "organization_id"
            not in Base.metadata.tables[
                f"oltp.{table_name}" if Base.metadata.schema else table_name
            ].c
        )


def test_membership_uniqueness_supports_tenant_bound_sessions() -> None:
    names = _constraint_names(OrganizationMembershipModel)
    assert "uq_memberships_organization_user" in names
    assert "uq_memberships_session_identity" in names


def test_audit_actor_organization_binding_preserves_history() -> None:
    columns = set(AuditEventModel.__table__.c.keys())
    assert {
        "actor_membership_id",
        "actor_user_id",
        "actor_service_principal_id",
    } <= columns
    user_fk = _constraint(AuditEventModel, "fk_audit_events_user_membership_identity")
    service_fk = _constraint(AuditEventModel, "fk_audit_events_service_identity")
    assert isinstance(user_fk, ForeignKeyConstraint)
    assert isinstance(service_fk, ForeignKeyConstraint)
    assert [column.name for column in user_fk.columns] == [
        "actor_membership_id",
        "actor_user_id",
        "organization_id",
    ]
    assert [column.name for column in service_fk.columns] == [
        "actor_service_principal_id",
        "organization_id",
    ]
    assert user_fk.ondelete == "RESTRICT"
    assert service_fk.ondelete == "RESTRICT"
    assert "uq_service_principals_audit_identity" in _constraint_names(
        ServicePrincipalModel
    )
    actor_constraint = _constraint(AuditEventModel, "ck_audit_events_actor_reference")
    assert isinstance(actor_constraint, CheckConstraint)
    actor_sql = str(actor_constraint.sqltext)
    assert "'webhook'" in actor_sql
    assert "actor_membership_id IS NULL" in actor_sql


def test_phase2_migration_is_single_additive_head_without_backfill() -> None:
    root = Path(__file__).resolve().parents[2]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    scripts = ScriptDirectory.from_config(config)
    assert scripts.get_heads() == ["4e72c1a9d5f0"]
    migration = (
        root / "alembic/versions/2d7f9a4c6b81_identity_tenancy_foundation.py"
    ).read_text()
    assert 'down_revision: str | Sequence[str] | None = "f4c9a1e27b63"' in migration
    assert "UPDATE OLTP.PROJECTS" not in migration.upper()
