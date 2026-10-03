from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

from app.core.config import SCM_SCHEMA, settings

# Use 'oltp' schema for Postgres, but keep it None for SQLite tests to avoid errors
schema_name = "oltp" if settings.database_url.startswith("postgresql") else None


class Base(DeclarativeBase):
    """Projects, pipelines, components and runs (schema `oltp`)."""

    metadata = MetaData(schema=schema_name)


class ScmBase(DeclarativeBase):
    """Git credentials and repositories (schema `scm`)."""

    metadata = MetaData(schema=SCM_SCHEMA)
