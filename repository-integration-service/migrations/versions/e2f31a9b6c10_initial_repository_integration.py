"""initial repository integration schema

Revision ID: e2f31a9b6c10
Revises:
Create Date: 2026-10-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ENUM, UUID

revision: str = "e2f31a9b6c10"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

provider_enum = ENUM("github", "bitbucket", name="git_provider", create_type=False)


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        provider_enum.create(bind, checkfirst=True)
        uuid_type = UUID(as_uuid=True)
        provider_column = provider_enum
    else:
        uuid_type = sa.Uuid(as_uuid=True)
        provider_column = sa.String(length=20)

    op.create_table(
        "repository_credentials",
        sa.Column("id", uuid_type, nullable=False),
        sa.Column("scope_id", uuid_type, nullable=False),
        sa.Column("provider", provider_column, nullable=False),
        sa.Column("username_value", sa.Text(), nullable=False),
        sa.Column("username_is_secret", sa.Boolean(), nullable=False),
        sa.Column("encrypted_pat_token", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_repository_credentials_scope_id",
        "repository_credentials",
        ["scope_id"],
    )
    op.create_table(
        "connected_repositories",
        sa.Column("id", uuid_type, nullable=False),
        sa.Column("scope_id", uuid_type, nullable=False),
        sa.Column("credential_id", uuid_type, nullable=False),
        sa.Column("provider", provider_column, nullable=False),
        sa.Column("external_id", sa.String(length=255), nullable=False),
        sa.Column("full_name", sa.String(length=500), nullable=False),
        sa.Column("default_branch", sa.String(length=255), nullable=False),
        sa.Column("repository_url", sa.String(length=1024), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["credential_id"], ["repository_credentials.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "scope_id",
            "provider",
            "external_id",
            name="uq_connected_repo_scope_provider_external",
        ),
    )
    op.create_index(
        "ix_connected_repositories_scope_id",
        "connected_repositories",
        ["scope_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_connected_repositories_scope_id", table_name="connected_repositories"
    )
    op.drop_table("connected_repositories")
    op.drop_index(
        "ix_repository_credentials_scope_id", table_name="repository_credentials"
    )
    op.drop_table("repository_credentials")
    if op.get_bind().dialect.name == "postgresql":
        provider_enum.drop(op.get_bind(), checkfirst=True)
