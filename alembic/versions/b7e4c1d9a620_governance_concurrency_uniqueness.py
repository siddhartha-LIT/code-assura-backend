"""Add race-safe governance approval and exception uniqueness."""

import sqlalchemy as sa

from alembic import op

revision: str = "b7e4c1d9a620"
down_revision: str | None = "f6a9d2c4e751"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_unique_constraint(
        "uq_governance_approval_change_actor",
        "governance_approvals",
        ["organization_id", "change_id", "actor_user_id"],
        schema="oltp",
    )
    op.create_index(
        "uq_governance_active_exception_subject",
        "governance_exceptions",
        [
            "organization_id",
            "change_id",
            "policy_version_id",
            "rule_reason_code",
            sa.text("(scope::jsonb)"),
        ],
        unique=True,
        schema="oltp",
        postgresql_where=sa.text("status IN ('REQUESTED','APPROVED')"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_governance_active_exception_subject",
        table_name="governance_exceptions",
        schema="oltp",
    )
    op.drop_constraint(
        "uq_governance_approval_change_actor",
        "governance_approvals",
        schema="oltp",
        type_="unique",
    )
