"""add component framework database and migration tool enums

Revision ID: c381f6a42b19
Revises: b918c4a62d70
Create Date: 2026-10-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ENUM

from alembic import op

revision: str = "c381f6a42b19"
down_revision: str | Sequence[str] | None = "b918c4a62d70"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

framework_enum = ENUM(
    "FastAPI",
    "Django",
    "Flask",
    "Next.js",
    "Vite",
    "Spring Boot",
    "Quarkus",
    name="pipeline_component_framework",
    schema="oltp",
    create_type=False,
)
database_enum = ENUM(
    "PostgreSQL",
    "MySQL",
    "MongoDB",
    name="pipeline_database_type",
    schema="oltp",
    create_type=False,
)
migration_tool_enum = ENUM(
    "Alembic",
    "Prisma",
    "Drizzle",
    "Flyway",
    "Liquibase",
    name="pipeline_migration_tool",
    schema="oltp",
    create_type=False,
)
language_enum = ENUM(
    "python",
    "react",
    "java",
    name="pipeline_component_language",
    schema="oltp",
    create_type=False,
)


def upgrade() -> None:
    bind = op.get_bind()
    framework_enum.create(bind, checkfirst=True)
    database_enum.create(bind, checkfirst=True)
    migration_tool_enum.create(bind, checkfirst=True)

    op.alter_column(
        "pipeline_components",
        "framework",
        type_=framework_enum,
        postgresql_using=(
            "(CASE lower(framework) "
            "WHEN 'fastapi' THEN 'FastAPI' "
            "WHEN 'django' THEN 'Django' "
            "WHEN 'flask' THEN 'Flask' "
            "WHEN 'next.js' THEN 'Next.js' "
            "WHEN 'vite' THEN 'Vite' "
            "WHEN 'spring boot' THEN 'Spring Boot' "
            "WHEN 'quarkus' THEN 'Quarkus' "
            "ELSE framework END)::text::oltp.pipeline_component_framework"
        ),
        schema="oltp",
    )
    op.add_column(
        "pipeline_components",
        sa.Column("database", database_enum, nullable=True),
        schema="oltp",
    )
    op.add_column(
        "pipeline_components",
        sa.Column("migration_tool", migration_tool_enum, nullable=True),
        schema="oltp",
    )
    op.execute(
        "UPDATE oltp.pipeline_components "
        "SET database = 'PostgreSQL'::oltp.pipeline_database_type, "
        "migration_tool = CASE language::text "
        "WHEN 'python' THEN 'Alembic'::oltp.pipeline_migration_tool "
        "WHEN 'react' THEN 'Prisma'::oltp.pipeline_migration_tool "
        "WHEN 'java' THEN 'Flyway'::oltp.pipeline_migration_tool END"
    )
    op.alter_column("pipeline_components", "database", nullable=False, schema="oltp")
    op.alter_column(
        "pipeline_components", "migration_tool", nullable=False, schema="oltp"
    )

    op.create_table(
        "supported_language_frameworks",
        sa.Column("language", language_enum, nullable=False),
        sa.Column("framework", framework_enum, nullable=False),
        sa.PrimaryKeyConstraint("language", "framework"),
        schema="oltp",
    )
    op.bulk_insert(
        sa.table(
            "supported_language_frameworks",
            sa.column("language", language_enum),
            sa.column("framework", framework_enum),
            schema="oltp",
        ),
        [
            {"language": "python", "framework": "FastAPI"},
            {"language": "python", "framework": "Django"},
            {"language": "python", "framework": "Flask"},
            {"language": "react", "framework": "Next.js"},
            {"language": "react", "framework": "Vite"},
            {"language": "java", "framework": "Spring Boot"},
            {"language": "java", "framework": "Quarkus"},
        ],
    )
    op.create_table(
        "supported_language_migration_tools",
        sa.Column("language", language_enum, nullable=False),
        sa.Column("migration_tool", migration_tool_enum, nullable=False),
        sa.PrimaryKeyConstraint("language", "migration_tool"),
        schema="oltp",
    )
    op.bulk_insert(
        sa.table(
            "supported_language_migration_tools",
            sa.column("language", language_enum),
            sa.column("migration_tool", migration_tool_enum),
            schema="oltp",
        ),
        [
            {"language": "python", "migration_tool": "Alembic"},
            {"language": "react", "migration_tool": "Prisma"},
            {"language": "react", "migration_tool": "Drizzle"},
            {"language": "java", "migration_tool": "Flyway"},
            {"language": "java", "migration_tool": "Liquibase"},
        ],
    )


def downgrade() -> None:
    op.drop_table("supported_language_migration_tools", schema="oltp")
    op.drop_table("supported_language_frameworks", schema="oltp")
    op.drop_column("pipeline_components", "migration_tool", schema="oltp")
    op.drop_column("pipeline_components", "database", schema="oltp")
    op.alter_column(
        "pipeline_components",
        "framework",
        type_=sa.String(length=100),
        postgresql_using="framework::text",
        schema="oltp",
    )
    migration_tool_enum.drop(op.get_bind(), checkfirst=True)
    database_enum.drop(op.get_bind(), checkfirst=True)
    framework_enum.drop(op.get_bind(), checkfirst=True)
