"""drop the old oltp copies of repository credentials and repositories

Git credentials and repository connections live in the `scm` schema
(created by a1f0c3e9b2d4). This revision drops the old copies from `oltp`,
but only after verifying every row exists in `scm` so no PAT is ever lost.

Revision ID: e7b4c2d90a15
Revises: a1f0c3e9b2d4
Create Date: 2026-10-02
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e7b4c2d90a15"
down_revision: str | Sequence[str] | None = "a1f0c3e9b2d4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

HANDED_OVER_TABLES = ("repositories", "repository_credentials")


def _rows_missing_in_scm(bind: sa.Connection, table: str) -> int:
    if bind.scalar(sa.text(f"SELECT to_regclass('oltp.{table}')")) is None:
        return 0
    total = bind.scalar(sa.text(f"SELECT count(*) FROM oltp.{table}"))
    if not total:
        return 0
    if bind.scalar(sa.text(f"SELECT to_regclass('scm.{table}')")) is None:
        return total
    return bind.scalar(
        sa.text(
            f"SELECT count(*) FROM oltp.{table} AS old "
            f"WHERE NOT EXISTS (SELECT 1 FROM scm.{table} AS new "
            "WHERE new.id::text = old.id::text)"
        )
    )


def upgrade() -> None:
    bind = op.get_bind()
    missing = {table: _rows_missing_in_scm(bind, table) for table in HANDED_OVER_TABLES}
    if any(missing.values()):
        raise RuntimeError(
            "Refusing to drop oltp git tables: rows not yet copied to "
            f"the scm schema ({missing}); resolve them, then retry."
        )
    op.execute("DROP TABLE IF EXISTS oltp.repositories")
    op.execute("DROP TABLE IF EXISTS oltp.repository_credentials")


def downgrade() -> None:
    # Recreates the empty legacy tables; the data stays in `scm`.
    op.create_table(
        "repository_credentials",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("pipeline_id", sa.String(length=36), nullable=False),
        sa.Column("provider", sa.String(length=20), nullable=False),
        sa.Column("credential_name", sa.String(length=255), nullable=False),
        sa.Column("username_value", sa.Text(), nullable=False),
        sa.Column("username_is_secret", sa.Boolean(), nullable=False),
        sa.Column("encrypted_pat_token", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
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
    op.create_table(
        "repositories",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("pipeline_id", sa.String(length=36), nullable=False),
        sa.Column("provider", sa.String(length=100), nullable=False),
        sa.Column("external_id", sa.String(length=255), nullable=False),
        sa.Column("full_name", sa.String(length=255), nullable=False),
        sa.Column("default_branch", sa.String(length=100), nullable=False),
        sa.Column("repository_url", sa.String(length=1024), nullable=True),
        sa.Column("credential_id", sa.Uuid(), nullable=True),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["pipeline_id"], ["oltp.pipelines.id"]),
        sa.ForeignKeyConstraint(
            ["credential_id"],
            ["oltp.repository_credentials.id"],
            name="fk_repositories_credential_id_repository_credentials",
        ),
        sa.PrimaryKeyConstraint("id"),
        schema="oltp",
    )
