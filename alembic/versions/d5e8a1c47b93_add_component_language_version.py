"""add component language version and supported runtime versions

Revision ID: d5e8a1c47b93
Revises: b03a7e4d1f62
Create Date: 2026-10-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ENUM

from alembic import op

revision: str = "d5e8a1c47b93"
down_revision: str | Sequence[str] | None = "b03a7e4d1f62"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

language_enum = ENUM(
    "python",
    "react",
    "java",
    name="pipeline_component_language",
    schema="oltp",
    create_type=False,
)

# Frozen seed: later catalog changes belong in their own migrations.
# (language, version, runtime_image, is_default, sort_order)
SEED_VERSIONS = (
    ("python", "3.14", "python:3.14-slim", False, 10),
    ("python", "3.13", "python:3.13-slim", True, 20),
    ("python", "3.12", "python:3.12-slim", False, 30),
    ("python", "3.11", "python:3.11-slim", False, 40),
    ("react", "24", "node:24-bookworm-slim", True, 10),
    ("react", "22", "node:22-bookworm-slim", False, 20),
    ("react", "20", "node:20-bookworm-slim", False, 30),
    ("java", "25", "eclipse-temurin:25-jdk", False, 10),
    ("java", "21", "eclipse-temurin:21-jdk", True, 20),
    ("java", "17", "eclipse-temurin:17-jdk", False, 30),
)


def upgrade() -> None:
    supported_versions = op.create_table(
        "supported_language_versions",
        sa.Column("language", language_enum, nullable=False),
        sa.Column("version", sa.String(length=20), nullable=False),
        sa.Column("runtime_image", sa.String(length=255), nullable=False),
        sa.Column(
            "is_default", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("language", "version"),
        schema="oltp",
    )
    # At most one default runtime per language.
    op.create_index(
        "uq_supported_language_versions_default",
        "supported_language_versions",
        ["language"],
        unique=True,
        schema="oltp",
        postgresql_where=sa.text("is_default"),
    )
    op.bulk_insert(
        supported_versions,
        [
            {
                "language": language,
                "version": version,
                "runtime_image": runtime_image,
                "is_default": is_default,
                "sort_order": sort_order,
            }
            for language, version, runtime_image, is_default, sort_order in (
                SEED_VERSIONS
            )
        ],
    )

    # Add nullable, backfill existing components with their language default,
    # then enforce NOT NULL and referential integrity.
    op.add_column(
        "pipeline_components",
        sa.Column("language_version", sa.String(length=20), nullable=True),
        schema="oltp",
    )
    op.execute(
        "UPDATE oltp.pipeline_components AS component "
        "SET language_version = supported.version "
        "FROM oltp.supported_language_versions AS supported "
        "WHERE supported.language = component.language "
        "AND supported.is_default"
    )
    op.alter_column(
        "pipeline_components", "language_version", nullable=False, schema="oltp"
    )
    op.create_foreign_key(
        "fk_pipeline_components_language_version",
        "pipeline_components",
        "supported_language_versions",
        ["language", "language_version"],
        ["language", "version"],
        source_schema="oltp",
        referent_schema="oltp",
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_pipeline_components_language_version",
        "pipeline_components",
        type_="foreignkey",
        schema="oltp",
    )
    op.drop_column("pipeline_components", "language_version", schema="oltp")
    op.drop_index(
        "uq_supported_language_versions_default",
        table_name="supported_language_versions",
        schema="oltp",
    )
    op.drop_table("supported_language_versions", schema="oltp")
