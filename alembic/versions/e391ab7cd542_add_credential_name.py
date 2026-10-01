"""add caller-facing repository credential name

Revision ID: e391ab7cd542
Revises: f6c2a93e410b
Create Date: 2026-10-01
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e391ab7cd542"
down_revision: str | Sequence[str] | None = "f6c2a93e410b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "repository_credentials",
        sa.Column("credential_name", sa.String(length=255), nullable=True),
        schema="oltp",
    )
    op.execute(
        "UPDATE oltp.repository_credentials "
        "SET credential_name = 'Imported credential ' || id "
        "WHERE credential_name IS NULL"
    )
    op.alter_column(
        "repository_credentials",
        "credential_name",
        existing_type=sa.String(length=255),
        nullable=False,
        schema="oltp",
    )


def downgrade() -> None:
    op.drop_column("repository_credentials", "credential_name", schema="oltp")
