"""use caller supplied string credential IDs

Revision ID: f4b827d1096c
Revises: e2f31a9b6c10
Create Date: 2026-10-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f4b827d1096c"
down_revision: str | Sequence[str] | None = "e2f31a9b6c10"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.drop_constraint(
            "connected_repositories_credential_id_fkey",
            "connected_repositories",
            type_="foreignkey",
        )
        op.alter_column(
            "connected_repositories",
            "credential_id",
            existing_type=sa.UUID(),
            type_=sa.String(length=255),
            existing_nullable=False,
            postgresql_using="credential_id::text",
        )
        op.alter_column(
            "repository_credentials",
            "id",
            existing_type=sa.UUID(),
            type_=sa.String(length=255),
            existing_nullable=False,
            postgresql_using="id::text",
        )
        op.create_foreign_key(
            "fk_connected_repositories_credential_id_repository_credentials",
            "connected_repositories",
            "repository_credentials",
            ["credential_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        return

    with op.batch_alter_table("connected_repositories") as batch_op:
        batch_op.alter_column(
            "credential_id",
            existing_type=sa.Uuid(as_uuid=True),
            type_=sa.String(length=255),
            existing_nullable=False,
        )
    with op.batch_alter_table("repository_credentials") as batch_op:
        batch_op.alter_column(
            "id",
            existing_type=sa.Uuid(as_uuid=True),
            type_=sa.String(length=255),
            existing_nullable=False,
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.drop_constraint(
            "fk_connected_repositories_credential_id_repository_credentials",
            "connected_repositories",
            type_="foreignkey",
        )
        op.alter_column(
            "connected_repositories",
            "credential_id",
            existing_type=sa.String(length=255),
            type_=sa.UUID(),
            existing_nullable=False,
            postgresql_using="credential_id::uuid",
        )
        op.alter_column(
            "repository_credentials",
            "id",
            existing_type=sa.String(length=255),
            type_=sa.UUID(),
            existing_nullable=False,
            postgresql_using="id::uuid",
        )
        op.create_foreign_key(
            "connected_repositories_credential_id_fkey",
            "connected_repositories",
            "repository_credentials",
            ["credential_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        return

    with op.batch_alter_table("connected_repositories") as batch_op:
        batch_op.alter_column(
            "credential_id",
            existing_type=sa.String(length=255),
            type_=sa.Uuid(as_uuid=True),
            existing_nullable=False,
        )
    with op.batch_alter_table("repository_credentials") as batch_op:
        batch_op.alter_column(
            "id",
            existing_type=sa.String(length=255),
            type_=sa.Uuid(as_uuid=True),
            existing_nullable=False,
        )
