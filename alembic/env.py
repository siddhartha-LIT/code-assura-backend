"""Alembic environment: one migration history for the whole backend.

Tables live in owned Postgres schemas. The version table stays in `oltp`.
"""

from logging.config import fileConfig

from sqlalchemy import engine_from_config, pool, text

from alembic import context
from app.core.config import IDENTITY_SCHEMA, INTEGRATIONS_SCHEMA, SCM_SCHEMA
from app.db.session import DATABASE_URL
from app.models import Base, IntegrationsBase, ScmBase

config = context.config
config.set_main_option("sqlalchemy.url", DATABASE_URL.replace("%", "%%"))

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = [Base.metadata, ScmBase.metadata, IntegrationsBase.metadata]
VERSION_SCHEMA = Base.metadata.schema
OWNED_SCHEMAS = {
    schema
    for schema in (
        VERSION_SCHEMA,
        SCM_SCHEMA,
        IDENTITY_SCHEMA,
        INTEGRATIONS_SCHEMA,
    )
    if schema
}
MIGRATION_LOCK_ID = 6_413_322_941_370_871


def include_name(name, type_, _parent_names) -> bool:
    # Never compare against (or drop) schemas this backend does not own.
    return type_ != "schema" or name in OWNED_SCHEMAS


def _configure(**kwargs) -> None:
    context.configure(
        target_metadata=target_metadata,
        include_schemas=True,
        include_name=include_name,
        version_table_schema=VERSION_SCHEMA,
        compare_type=True,
        **kwargs,
    )


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode (emit SQL to stdout)."""
    _configure(
        url=config.get_main_option("sqlalchemy.url"),
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode (connect to database)."""
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        connection.execute(
            text("SELECT pg_advisory_lock(:lock_id)"),
            {"lock_id": MIGRATION_LOCK_ID},
        )
        try:
            for schema in sorted(OWNED_SCHEMAS):
                connection.execute(text(f"CREATE SCHEMA IF NOT EXISTS {schema}"))
            connection.commit()
            _configure(connection=connection)
            with context.begin_transaction():
                context.run_migrations()
        finally:
            connection.execute(
                text("SELECT pg_advisory_unlock(:lock_id)"),
                {"lock_id": MIGRATION_LOCK_ID},
            )
            connection.commit()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
