"""enforce pipelines.current_config_version_id references a config version

The ORM always declared this foreign key but no migration created it, so a
pipeline could point at a configuration version that does not exist.

Revision ID: f2a9d6b1c384
Revises: e7b4c2d90a15
Create Date: 2026-10-02
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f2a9d6b1c384"
down_revision: str | Sequence[str] | None = "e7b4c2d90a15"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FK_NAME = "fk_pipelines_current_config_version_id"


def upgrade() -> None:
    dangling = op.get_bind().scalar(
        sa.text(
            "SELECT count(*) FROM oltp.pipelines AS p "
            "WHERE p.current_config_version_id IS NOT NULL "
            "AND NOT EXISTS (SELECT 1 FROM oltp.pipeline_config_versions AS c "
            "WHERE c.id = p.current_config_version_id)"
        )
    )
    if dangling:
        raise RuntimeError(
            f"{dangling} pipeline(s) reference a missing configuration version; "
            "fix oltp.pipelines.current_config_version_id before upgrading."
        )
    op.create_foreign_key(
        FK_NAME,
        "pipelines",
        "pipeline_config_versions",
        ["current_config_version_id"],
        ["id"],
        source_schema="oltp",
        referent_schema="oltp",
    )


def downgrade() -> None:
    op.drop_constraint(FK_NAME, "pipelines", type_="foreignkey", schema="oltp")
