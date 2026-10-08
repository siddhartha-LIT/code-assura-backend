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
    pipeline_workspace_root: Path = Field(
        default=Path(".pipeline-workspaces"), alias="PIPELINE_WORKSPACE_ROOT"
    )
    docker_workspace_volume: str | None = Field(
        default=None, alias="DOCKER_WORKSPACE_VOLUME"
    )
    docker_command_timeout_seconds: int = Field(
        default=900, alias="DOCKER_COMMAND_TIMEOUT_SECONDS"
    )
    acr_login_server: str | None = Field(default=None, alias="ACR_LOGIN_SERVER")
    acr_repository: str | None = Field(default=None, alias="ACR_REPOSITORY")
    azure_resource_group: str | None = Field(
        default=None, alias="AZURE_RESOURCE_GROUP"
    )
    azure_container_app_name: str | None = Field(
        default=None, alias="AZURE_CONTAINER_APP_NAME"
    )
    application_health_url: str | None = Field(
        default=None, alias="APPLICATION_HEALTH_URL"
    )
    cors_origins: str = Field(
        default="http://localhost:5173,http://127.0.0.1:5173",
        alias="CORS_ORIGINS",
    )


settings = Settings()
