from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    repository_database_url: str = Field(
        default="sqlite:///./repository-integration-service.db",
        alias="REPOSITORY_DATABASE_URL",
    )
    service_api_key: str | None = Field(default=None, alias="SERVICE_API_KEY")
    credential_encryption_key: str | None = Field(
        default=None, alias="CREDENTIAL_ENCRYPTION_KEY"
    )
    provider_timeout_seconds: float = Field(
        default=10.0, alias="PROVIDER_TIMEOUT_SECONDS", gt=0, le=60
    )


settings = Settings()
