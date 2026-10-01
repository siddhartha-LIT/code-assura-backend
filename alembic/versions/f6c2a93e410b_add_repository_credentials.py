"""add pipeline repository credentials

Revision ID: f6c2a93e410b
Revises: c381f6a42b19
Create Date: 2026-10-01
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f6c2a93e410b"
down_revision: str | Sequence[str] | None = "c381f6a42b19"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "repository_credentials",
        sa.Column("id", sa.String(length=255), nullable=False),
        sa.Column("pipeline_id", sa.String(length=36), nullable=False),
        sa.Column("provider", sa.String(length=20), nullable=False),
        sa.Column("username_value", sa.Text(), nullable=False),
        sa.Column("username_is_secret", sa.Boolean(), nullable=False),
        sa.Column("encrypted_pat_token", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["pipeline_id"],
            ["oltp.pipelines.id"],
            name="fk_repository_credentials_pipeline_id",
        ),
        sa.PrimaryKeyConstraint("id"),
        schema="oltp",
    )
    op.create_index(
        "ix_oltp_repository_credentials_pipeline_id",
        "repository_credentials",
        ["pipeline_id"],
        schema="oltp",
    )
    op.add_column(
        "repositories",
        sa.Column("credential_id", sa.String(length=255), nullable=True),
        schema="oltp",
    )
    op.add_column(
        "repositories",
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        schema="oltp",
    )
    op.create_foreign_key(
        "fk_repositories_credential_id_repository_credentials",
        "repositories",
        "repository_credentials",
        ["credential_id"],
        ["id"],
        source_schema="oltp",
        referent_schema="oltp",
    )
    op.alter_column("repositories", "description", server_default=None, schema="oltp")
    op.alter_column(
        "repository_credentials", "description", server_default=None, schema="oltp"
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_repositories_credential_id_repository_credentials",
        "repositories",
        schema="oltp",
        type_="foreignkey",
    )
    op.drop_column("repositories", "description", schema="oltp")
    op.drop_column("repositories", "credential_id", schema="oltp")
    op.drop_index(
        "ix_oltp_repository_credentials_pipeline_id",
        table_name="repository_credentials",
        schema="oltp",
    )
    op.drop_table("repository_credentials", schema="oltp")
