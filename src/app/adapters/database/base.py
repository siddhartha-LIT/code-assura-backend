from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

from app.config import settings

# Use 'oltp' schema for Postgres, but keep it None for SQLite tests to avoid errors
schema_name = "oltp" if settings.database_url.startswith("postgresql") else None


class Base(DeclarativeBase):
    metadata = MetaData(schema=schema_name)
