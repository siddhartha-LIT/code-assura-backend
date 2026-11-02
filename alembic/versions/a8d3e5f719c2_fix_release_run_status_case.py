"""Align immutable releases with uppercase pipeline execution statuses."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a8d3e5f719c2"
down_revision: str | None = "f7c8d9e0a1b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint(
        "fk_releases_verified_run_evidence",
        "releases",
        schema="oltp",
        type_="foreignkey",
    )
    op.drop_constraint(
        "ck_releases_source_run_passed",
        "releases",
        schema="oltp",
        type_="check",
    )
    op.execute("UPDATE oltp.releases SET source_run_status = upper(source_run_status)")
    op.alter_column(
        "releases",
        "source_run_status",
        schema="oltp",
        server_default="PASSED",
        existing_type=sa.String(50),
        existing_nullable=False,
    )
    op.create_check_constraint(
        "ck_releases_source_run_passed",
        "releases",
        "source_run_status = 'PASSED'",
        schema="oltp",
    )
    op.create_foreign_key(
        "fk_releases_verified_run_evidence",
        "releases",
        "pipeline_runs",
        [
            "pipeline_id",
            "run_id",
            "pipeline_config_version_id",
            "repository_id",
            "source_commit",
            "source_run_status",
        ],
        [
            "pipeline_id",
            "id",
            "config_version_id",
            "repository_id",
            "source_commit",
            "status",
        ],
        source_schema="oltp",
        referent_schema="oltp",
        ondelete="RESTRICT",
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_releases_verified_run_evidence",
        "releases",
        schema="oltp",
        type_="foreignkey",
    )
    op.drop_constraint(
        "ck_releases_source_run_passed",
        "releases",
        schema="oltp",
        type_="check",
    )
    op.alter_column(
        "releases",
        "source_run_status",
        schema="oltp",
        server_default="passed",
        existing_type=sa.String(50),
        existing_nullable=False,
    )
    op.create_check_constraint(
        "ck_releases_source_run_passed",
        "releases",
        "source_run_status = 'passed'",
        schema="oltp",
    )
