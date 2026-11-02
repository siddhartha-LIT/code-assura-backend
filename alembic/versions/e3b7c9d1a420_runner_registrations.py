"""authenticated runner heartbeat registrations

Revision ID: e3b7c9d1a420
Revises: c5a91e7d4f20
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e3b7c9d1a420"
down_revision: str | Sequence[str] | None = "c5a91e7d4f20"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "runner_registrations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("worker_id", sa.String(255), nullable=False),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("capabilities", sa.JSON(), nullable=False),
        sa.Column("blockers", sa.JSON(), nullable=False),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "provider IN ('LOCAL_DOCKER','AZURE')",
            name="ck_runner_registrations_provider",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["identity.organizations.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "organization_id", "provider", name="uq_runner_registrations_org_provider"
        ),
        schema="oltp",
    )


def downgrade() -> None:
    op.drop_table("runner_registrations", schema="oltp")
