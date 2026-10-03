from pathlib import Path

from pydantic import Field, computed_field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Local runs read the repository-root .env (app/core/config.py -> 2 levels
# up). Containers have no such file and get settings from the environment.
ENV_PATH = Path(__file__).resolve().parents[2] / ".env"

# Git integration tables (credentials, repositories) live in their own
# Postgres schema, next to the pipeline tables in `oltp`.
SCM_SCHEMA = "scm"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ENV_PATH, env_file_encoding="utf-8", extra="ignore"
    )

    # App Settings
    use_database: bool = Field(default=True, alias="USE_DATABASE")

    # OLTP Settings
    postgres_user: str = Field(default="admin", alias="POSTGRES_USER")
    postgres_password: str = Field(default="password", alias="POSTGRES_PASSWORD")
    postgres_db: str = Field(default="devsecops", alias="POSTGRES_DB")
    postgres_host: str = Field(default="localhost", alias="POSTGRES_HOST")
    postgres_port: int = Field(default=5432, alias="POSTGRES_PORT")

    @computed_field
    @property
    def database_url(self) -> str:
        return (
            f"postgresql://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    # OLAP Settings
    clickhouse_user: str = Field(default="admin", alias="CLICKHOUSE_USER")
    clickhouse_password: str = Field(default="password", alias="CLICKHOUSE_PASSWORD")
    clickhouse_db: str = Field(default="devsecops_olap", alias="CLICKHOUSE_DB")
    clickhouse_host: str = Field(default="localhost", alias="CLICKHOUSE_HOST")
    clickhouse_port: int = Field(default=8123, alias="CLICKHOUSE_PORT")

    # Git integration: PAT encryption key (Fernet) and provider HTTP timeout
    credential_encryption_key: str | None = Field(
        default=None, alias="CREDENTIAL_ENCRYPTION_KEY"
    )
    upstream_timeout_seconds: float = Field(
        default=10.0, alias="UPSTREAM_TIMEOUT_SECONDS"
    )


settings = Settings()
