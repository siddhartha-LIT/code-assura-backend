"""create scm schema and take over git data from the oltp schema

Creates the git integration tables in `scm` and copies any credentials
and repository connections previously stored in `oltp`. The copy is
idempotent; the next revision (e7b4c2d90a15) drops the old tables only
once every row is present here.

Revision ID: a1f0c3e9b2d4
Revises: d5e8a1c47b93
Create Date: 2026-10-02
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a1f0c3e9b2d4"
down_revision: str | Sequence[str] | None = "d5e8a1c47b93"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "scm"
PROVIDER_CHECK = "provider IN ('github', 'bitbucket')"


def upgrade() -> None:
    op.create_table(
        "repository_credentials",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("pipeline_id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.String(length=20), nullable=False),
        sa.Column("credential_name", sa.String(length=255), nullable=False),
        sa.Column("username_value", sa.Text(), nullable=False),
        sa.Column("username_is_secret", sa.Boolean(), nullable=False),
        sa.Column("encrypted_pat_token", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(PROVIDER_CHECK, name="git_provider"),
        sa.PrimaryKeyConstraint("id"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_repository_credentials_pipeline_created",
        "repository_credentials",
        ["pipeline_id", "created_at"],
        schema=SCHEMA,
    )
    op.create_table(
        "repositories",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("pipeline_id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.String(length=20), nullable=False),
        sa.Column("external_id", sa.String(length=255), nullable=False),
        sa.Column("full_name", sa.String(length=255), nullable=False),
        sa.Column("default_branch", sa.String(length=255), nullable=False),
        sa.Column("repository_url", sa.String(length=1024), nullable=False),
        sa.Column("credential_id", sa.Uuid(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(PROVIDER_CHECK, name="git_provider"),
        sa.ForeignKeyConstraint(
            ["credential_id"], [f"{SCHEMA}.repository_credentials.id"]
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "pipeline_id",
            "provider",
            "external_id",
            name="uq_repositories_pipeline_provider_external",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_repositories_pipeline_created",
        "repositories",
        ["pipeline_id", "created_at"],
        schema=SCHEMA,
    )

    bind = op.get_bind()
    if bind.scalar(sa.text("SELECT to_regclass('oltp.repository_credentials')")):
        op.execute(
            "INSERT INTO scm.repository_credentials (id, pipeline_id, provider, "
            "credential_name, username_value, username_is_secret, "
            "encrypted_pat_token, description, created_at) "
            "SELECT id::uuid, pipeline_id::uuid, provider, credential_name, "
            "username_value, username_is_secret, encrypted_pat_token, "
            "description, created_at FROM oltp.repository_credentials "
            "ON CONFLICT (id) DO NOTHING"
        )
    if bind.scalar(sa.text("SELECT to_regclass('oltp.repositories')")):
        # Pre-integration rows (no credential/URL, e.g. generic-scm) cannot be
        # represented; they are left behind and block the oltp drop
        # migration (e7b4c2d90a15) so a human decides what to do with them.
        op.execute(
            "INSERT INTO scm.repositories (id, pipeline_id, provider, "
            "external_id, full_name, default_branch, repository_url, "
            "credential_id, description, created_at) "
            "SELECT id::uuid, pipeline_id::uuid, provider, external_id, "
            "full_name, default_branch, repository_url, credential_id, "
            "description, created_at FROM oltp.repositories "
            "WHERE credential_id IS NOT NULL AND repository_url IS NOT NULL "
            "AND provider IN ('github', 'bitbucket') "
            "ON CONFLICT DO NOTHING"
        )


def downgrade() -> None:
    op.drop_table("repositories", schema=SCHEMA)
    op.drop_table("repository_credentials", schema=SCHEMA)
