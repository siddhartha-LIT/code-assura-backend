"""convert credential keys to generated UUIDs

Revision ID: b03a7e4d1f62
Revises: e391ab7cd542
Create Date: 2026-10-01
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b03a7e4d1f62"
down_revision: str | Sequence[str] | None = "e391ab7cd542"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint(
        "fk_repositories_credential_id_repository_credentials",
        "repositories",
        schema="oltp",
        type_="foreignkey",
    )

    op.execute(
        "CREATE TEMP TABLE credential_id_migration_map ON COMMIT DROP AS "
        "SELECT id AS old_id, gen_random_uuid()::text AS new_id "
        "FROM oltp.repository_credentials "
        "WHERE id !~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'"
    )
    op.execute(
        "UPDATE oltp.repository_credentials AS credential "
        "SET credential_name = mapping.old_id "
        "FROM credential_id_migration_map AS mapping "
        "WHERE credential.id = mapping.old_id "
        "AND credential.credential_name = 'Imported credential ' || mapping.old_id"
    )
    op.execute(
        "UPDATE oltp.repositories AS repository "
        "SET credential_id = mapping.new_id "
        "FROM credential_id_migration_map AS mapping "
        "WHERE repository.credential_id = mapping.old_id"
    )
    op.execute(
        "UPDATE oltp.repository_credentials AS credential "
        "SET id = mapping.new_id "
        "FROM credential_id_migration_map AS mapping "
        "WHERE credential.id = mapping.old_id"
    )

    op.alter_column(
        "repository_credentials",
        "id",
        existing_type=sa.String(length=255),
        type_=sa.Uuid(as_uuid=True),
        existing_nullable=False,
        postgresql_using="id::uuid",
        schema="oltp",
    )
    op.alter_column(
        "repositories",
        "credential_id",
        existing_type=sa.String(length=255),
        type_=sa.Uuid(as_uuid=True),
        existing_nullable=True,
        postgresql_using="credential_id::uuid",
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


def downgrade() -> None:
    op.drop_constraint(
        "fk_repositories_credential_id_repository_credentials",
        "repositories",
        schema="oltp",
        type_="foreignkey",
    )
    op.alter_column(
        "repositories",
        "credential_id",
        existing_type=sa.Uuid(as_uuid=True),
        type_=sa.String(length=255),
        existing_nullable=True,
        postgresql_using="credential_id::text",
        schema="oltp",
    )
    op.alter_column(
        "repository_credentials",
        "id",
        existing_type=sa.Uuid(as_uuid=True),
        type_=sa.String(length=255),
        existing_nullable=False,
        postgresql_using="id::text",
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
