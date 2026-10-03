"""use database enums for pipeline components

Revision ID: b918c4a62d70
Revises: a7d9403b2f61
Create Date: 2026-10-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ENUM

from alembic import op

revision: str = "b918c4a62d70"
down_revision: str | Sequence[str] | None = "a7d9403b2f61"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

component_type_enum = ENUM(
    "backend",
    "frontend",
    name="pipeline_component_type",
    schema="oltp",
    create_type=False,
)
component_language_enum = ENUM(
    "python",
    "react",
    "java",
    name="pipeline_component_language",
    schema="oltp",
    create_type=False,
)
artifact_type_enum = ENUM(
    "oci_container", name="pipeline_artifact_type", schema="oltp", create_type=False
)


def upgrade() -> None:
    bind = op.get_bind()
    component_type_enum.create(bind, checkfirst=True)
    component_language_enum.create(bind, checkfirst=True)
    artifact_type_enum.create(bind, checkfirst=True)

    op.alter_column(
        "pipeline_components",
        "component",
        type_=component_type_enum,
        postgresql_using="component::text::oltp.pipeline_component_type",
        schema="oltp",
    )
    op.alter_column(
        "pipeline_components",
        "language",
        type_=component_language_enum,
        postgresql_using="language::text::oltp.pipeline_component_language",
        schema="oltp",
    )
    op.alter_column(
        "pipeline_components",
        "artifact_type",
        type_=artifact_type_enum,
        postgresql_using="artifact_type::text::oltp.pipeline_artifact_type",
        schema="oltp",
    )

    op.create_table(
        "supported_component_languages",
        sa.Column("component", component_type_enum, nullable=False),
        sa.Column("language", component_language_enum, nullable=False),
        sa.PrimaryKeyConstraint("component", "language"),
        schema="oltp",
    )
    op.bulk_insert(
        sa.table(
            "supported_component_languages",
            sa.column("component", component_type_enum),
            sa.column("language", component_language_enum),
            schema="oltp",
        ),
        [
            {"component": "backend", "language": "python"},
            {"component": "backend", "language": "java"},
            {"component": "frontend", "language": "react"},
        ],
    )


def downgrade() -> None:
    op.drop_table("supported_component_languages", schema="oltp")
    op.alter_column(
        "pipeline_components",
        "artifact_type",
        type_=sa.String(length=50),
        postgresql_using="artifact_type::text",
        schema="oltp",
    )
    op.alter_column(
        "pipeline_components",
        "language",
        type_=sa.String(length=50),
        postgresql_using="language::text",
        schema="oltp",
    )
    op.alter_column(
        "pipeline_components",
        "component",
        type_=sa.String(length=50),
        postgresql_using="component::text",
        schema="oltp",
    )
    artifact_type_enum.drop(op.get_bind(), checkfirst=True)
    component_language_enum.drop(op.get_bind(), checkfirst=True)
    component_type_enum.drop(op.get_bind(), checkfirst=True)
