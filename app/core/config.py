from pathlib import Path
from urllib.parse import quote

from pydantic import Field, SecretStr, computed_field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Local runs read the repository-root .env (app/core/config.py -> 2 levels
# up). Containers have no such file and get settings from the environment.
ENV_PATH = Path(__file__).resolve().parents[2] / ".env"

# Git integration tables (credentials, repositories) live in their own
# Postgres schema, next to the pipeline tables in `oltp`.
SCM_SCHEMA = "scm"

# Authentication, tenant membership, sessions, and audit records are isolated
# from the delivery data model. Tenant ownership still flows from projects.
IDENTITY_SCHEMA = "identity"
INTEGRATIONS_SCHEMA = "integrations"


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
        user = quote(self.postgres_user, safe="")
        password = quote(self.postgres_password, safe="")
        return (
            f"postgresql://{user}:{password}"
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
    pipeline_max_concurrent_runs: int = Field(
        default=4, ge=1, alias="PIPELINE_MAX_CONCURRENT_RUNS"
    )
    pipeline_cleanup_after_run: bool = Field(
        default=False, alias="PIPELINE_CLEANUP_AFTER_RUN"
    )
    pipeline_log_batch_size: int = Field(
        default=50, ge=1, alias="PIPELINE_LOG_BATCH_SIZE"
    )
    pipeline_log_flush_interval_seconds: float = Field(
        default=0.5, gt=0, alias="PIPELINE_LOG_FLUSH_INTERVAL_SECONDS"
    )
    pipeline_log_batch_max_bytes: int = Field(
        default=262_144, ge=1024, alias="PIPELINE_LOG_BATCH_MAX_BYTES"
    )
    pipeline_step_log_max_bytes: int = Field(
        default=10_485_760, ge=65_536, alias="PIPELINE_STEP_LOG_MAX_BYTES"
    )
    pipeline_run_log_max_bytes: int = Field(
        default=104_857_600, ge=65_536, alias="PIPELINE_RUN_LOG_MAX_BYTES"
    )
    pipeline_log_preview_max_bytes: int = Field(
        default=262_144, ge=1024, alias="PIPELINE_LOG_PREVIEW_MAX_BYTES"
    )
    pipeline_log_detail_max_entries: int = Field(
        default=2_000, ge=1, le=20_000, alias="PIPELINE_LOG_DETAIL_MAX_ENTRIES"
    )
    pipeline_executor_capture_max_bytes: int = Field(
        default=262_144, ge=1024, alias="PIPELINE_EXECUTOR_CAPTURE_MAX_BYTES"
    )
    pipeline_iac_scanning_enabled: bool = Field(
        default=False, alias="PIPELINE_IAC_SCANNING_ENABLED"
    )
    pipeline_license_allow: str = Field(default="", alias="PIPELINE_LICENSE_ALLOW")
    pipeline_license_deny: str = Field(default="", alias="PIPELINE_LICENSE_DENY")
    pipeline_license_review: str = Field(default="", alias="PIPELINE_LICENSE_REVIEW")
    pipeline_approved_technologies: str = Field(
        default="", alias="PIPELINE_APPROVED_TECHNOLOGIES"
    )
    pipeline_cosign_enabled: bool = Field(
        default=False, alias="PIPELINE_COSIGN_ENABLED"
    )
    pipeline_cosign_certificate_oidc_issuer: str = Field(
        default="", alias="PIPELINE_COSIGN_CERTIFICATE_OIDC_ISSUER"
    )
    pipeline_cosign_certificate_identity: str = Field(
        default="", alias="PIPELINE_COSIGN_CERTIFICATE_IDENTITY"
    )
    execution_job_lease_seconds: int = Field(
        default=120, alias="EXECUTION_JOB_LEASE_SECONDS", ge=30, le=3600
    )
    execution_job_max_attempts: int = Field(
        default=3, alias="EXECUTION_JOB_MAX_ATTEMPTS", ge=1, le=10
    )
    execution_job_retry_delay_seconds: int = Field(
        default=30, alias="EXECUTION_JOB_RETRY_DELAY_SECONDS", ge=1, le=3600
    )
    execution_tenant_concurrency: int = Field(
        default=2, alias="EXECUTION_TENANT_CONCURRENCY", ge=1, le=32
    )
    execution_runner_mode: str = Field(
        default="disabled",
        alias="EXECUTION_RUNNER_MODE",
        pattern="^(disabled|isolated|legacy_host)$",
    )
    execution_runner_provider: str = Field(
        default="DISABLED",
        alias="EXECUTION_RUNNER_PROVIDER",
        pattern="^(DISABLED|LOCAL_DOCKER|AZURE)$",
    )
    local_docker_worker_token: SecretStr | None = Field(
        default=None, alias="LOCAL_DOCKER_WORKER_TOKEN"
    )
    qaops_hmac_secret: SecretStr | None = Field(default=None, alias="QAOPS_HMAC_SECRET")
    local_docker_worker_organization_id: str | None = Field(
        default=None, alias="LOCAL_DOCKER_WORKER_ORGANIZATION_ID"
    )
    local_docker_worker_api_url: str = Field(
        default="http://localhost:8000", alias="LOCAL_DOCKER_WORKER_API_URL"
    )
    local_docker_heartbeat_seconds: int = Field(
        default=15, alias="LOCAL_DOCKER_HEARTBEAT_SECONDS", ge=5, le=60
    )
    local_docker_heartbeat_ttl_seconds: int = Field(
        default=45, alias="LOCAL_DOCKER_HEARTBEAT_TTL_SECONDS", ge=15, le=300
    )
    local_docker_cpu_limit: float = Field(
        default=2.0, alias="LOCAL_DOCKER_CPU_LIMIT", gt=0, le=4
    )
    local_docker_memory_limit: str = Field(
        default="2g", alias="LOCAL_DOCKER_MEMORY_LIMIT", pattern="^[1-9][0-9]*(m|g)$"
    )
    local_docker_pids_limit: int = Field(
        default=256, alias="LOCAL_DOCKER_PIDS_LIMIT", ge=32, le=1024
    )
    local_docker_user: str = Field(
        default="65532:65532", alias="LOCAL_DOCKER_USER", pattern="^[0-9]+:[0-9]+$"
    )
    local_docker_source_image: str = Field(
        default="alpine/git:2.47.2", alias="LOCAL_DOCKER_SOURCE_IMAGE"
    )
    allow_unsafe_legacy_host_execution: bool = Field(
        default=False, alias="ALLOW_UNSAFE_LEGACY_HOST_EXECUTION"
    )
    execution_shutdown_grace_seconds: int = Field(
        default=15, alias="EXECUTION_SHUTDOWN_GRACE_SECONDS", ge=1, le=120
    )
    trivy_db_cache_volume: str = Field(
        default="devsecops-trivy-db-cache", alias="TRIVY_DB_CACHE_VOLUME"
    )
    docker_workspace_volume: str | None = Field(
        default=None, alias="DOCKER_WORKSPACE_VOLUME"
    )
    docker_command_timeout_seconds: int = Field(
        default=900, alias="DOCKER_COMMAND_TIMEOUT_SECONDS"
    )
    acr_login_server: str | None = Field(default=None, alias="ACR_LOGIN_SERVER")
    acr_repository: str | None = Field(default=None, alias="ACR_REPOSITORY")
    acr_subscription_id: str | None = Field(default=None, alias="ACR_SUBSCRIPTION_ID")
    acr_azure_connection_id: str | None = Field(
        default=None, alias="ACR_AZURE_CONNECTION_ID"
    )
    acr_registry_resource_id: str | None = Field(
        default=None, alias="ACR_REGISTRY_RESOURCE_ID"
    )
    azure_resource_group: str | None = Field(default=None, alias="AZURE_RESOURCE_GROUP")
    azure_container_app_name: str | None = Field(
        default=None, alias="AZURE_CONTAINER_APP_NAME"
    )
    application_health_url: str | None = Field(
        default=None, alias="APPLICATION_HEALTH_URL"
    )
    monitoring_local_health_sources: str = Field(
        default="{}", alias="MONITORING_LOCAL_HEALTH_SOURCES"
    )
    monitoring_local_allowed_hosts: str = Field(
        default="", alias="MONITORING_LOCAL_ALLOWED_HOSTS"
    )
    monitoring_local_allow_http: bool = Field(
        default=False, alias="MONITORING_LOCAL_ALLOW_HTTP"
    )
    monitoring_probe_timeout_seconds: float = Field(
        default=3.0,
        alias="MONITORING_PROBE_TIMEOUT_SECONDS",
        ge=0.2,
        le=10,
    )
    monitoring_freshness_seconds: int = Field(
        default=60, alias="MONITORING_FRESHNESS_SECONDS", ge=5, le=300
    )
    monitoring_max_targets_per_query: int = Field(
        default=100,
        alias="MONITORING_MAX_TARGETS_PER_QUERY",
        ge=1,
        le=500,
    )
    observability_enabled: bool = Field(
        default=False, alias="OBSERVABILITY_ENABLED"
    )
    metrics_bearer_token: SecretStr | None = Field(
        default=None, alias="METRICS_BEARER_TOKEN"
    )
    metrics_bearer_token_file: str | None = Field(
        default=None, alias="METRICS_BEARER_TOKEN_FILE"
    )
    worker_metrics_host: str = Field(
        default="127.0.0.1", alias="WORKER_METRICS_HOST"
    )
    worker_metrics_port: int = Field(
        default=9101, alias="WORKER_METRICS_PORT", ge=1024, le=65535
    )
    otel_enabled: bool = Field(default=False, alias="OTEL_ENABLED")
    otel_exporter_otlp_endpoint: str | None = Field(
        default=None, alias="OTEL_EXPORTER_OTLP_ENDPOINT"
    )
    otel_service_name: str = Field(
        default="orvion-api", alias="OTEL_SERVICE_NAME"
    )
    deployment_environment: str = Field(
        default="local", alias="DEPLOYMENT_ENVIRONMENT"
    )
    structured_logging_enabled: bool = Field(
        default=True, alias="STRUCTURED_LOGGING_ENABLED"
    )
    loki_query_url: str | None = Field(default=None, alias="LOKI_QUERY_URL")
    azure_management_endpoint: str = Field(
        default="https://management.azure.com",
        alias="AZURE_MANAGEMENT_ENDPOINT",
    )
    azure_allow_local_cli_auth: bool = Field(
        default=False, alias="AZURE_ALLOW_LOCAL_CLI_AUTH"
    )
    azure_cli_process_timeout_seconds: int = Field(
        default=10, ge=2, le=60, alias="AZURE_CLI_PROCESS_TIMEOUT_SECONDS"
    )
    azure_federated_token_file: str | None = Field(
        default=None, alias="AZURE_FEDERATED_TOKEN_FILE"
    )
    azure_service_principal_client_id: str | None = Field(
        default=None, alias="AZURE_SERVICE_PRINCIPAL_CLIENT_ID"
    )
    azure_client_secret_file: str | None = Field(
        default=None, alias="AZURE_CLIENT_SECRET_FILE"
    )
    azure_runner_execution_enabled: bool = Field(
        default=False, alias="AZURE_RUNNER_EXECUTION_ENABLED"
    )
    project_deployment_execution_enabled: bool = Field(
        default=False, alias="PROJECT_DEPLOYMENT_EXECUTION_ENABLED"
    )
    project_deployment_approved_resource_ids: str = Field(
        default="", alias="PROJECT_DEPLOYMENT_APPROVED_RESOURCE_IDS"
    )
    project_deployment_poll_interval_seconds: float = Field(
        default=5.0,
        alias="PROJECT_DEPLOYMENT_POLL_INTERVAL_SECONDS",
        ge=0.1,
        le=60,
    )
    project_deployment_timeout_seconds: int = Field(
        default=900,
        alias="PROJECT_DEPLOYMENT_TIMEOUT_SECONDS",
        ge=30,
        le=3600,
    )
    approval_email_enabled: bool = Field(default=False, alias="APPROVAL_EMAIL_ENABLED")
    security_scan_retention_days: int = Field(
        default=90, alias="SECURITY_SCAN_RETENTION_DAYS", ge=1, le=3650
    )
    performance_allowed_hosts: str = Field(
        default="", alias="PERFORMANCE_ALLOWED_HOSTS"
    )
    performance_log_max_bytes: int = Field(
        default=262_144, alias="PERFORMANCE_LOG_MAX_BYTES", ge=4096, le=5_242_880
    )
    performance_evidence_max_age_seconds: int = Field(
        default=604_800,
        alias="PERFORMANCE_EVIDENCE_MAX_AGE_SECONDS",
        ge=60,
        le=31_536_000,
    )
    approval_email_tenant_id: str | None = Field(
        default=None, alias="APPROVAL_EMAIL_TENANT_ID"
    )
    approval_email_sender: str | None = Field(
        default=None, alias="APPROVAL_EMAIL_SENDER"
    )
    approval_email_recipients: str = Field(
        default="", alias="APPROVAL_EMAIL_RECIPIENTS"
    )
    approval_email_approvals_url: str = Field(
        default="http://localhost:5175/devops/releases",
        alias="APPROVAL_EMAIL_APPROVALS_URL",
    )
    azure_runner_approved_resource_ids: str = Field(
        default="", alias="AZURE_RUNNER_APPROVED_RESOURCE_IDS"
    )
    azure_runner_request_timeout_seconds: float = Field(
        default=30.0,
        alias="AZURE_RUNNER_REQUEST_TIMEOUT_SECONDS",
        gt=0,
        le=120,
    )
    azure_artifact_max_bytes: int = Field(
        default=104_857_600,
        alias="AZURE_ARTIFACT_MAX_BYTES",
        ge=1,
        le=5_368_709_120,
    )
    cors_origins: str = Field(
        default="http://localhost:5175,http://127.0.0.1:5175",
        alias="CORS_ORIGINS",
    )

    # Browser authentication remains disabled until provider configuration and
    # API authorization are deliberately rolled out.
    auth_enabled: bool = Field(default=False, alias="AUTH_ENABLED")
    oidc_provider_name: str = Field(default="oidc", alias="OIDC_PROVIDER_NAME")
    oidc_issuer_url: str | None = Field(default=None, alias="OIDC_ISSUER_URL")
    oidc_client_id: str | None = Field(default=None, alias="OIDC_CLIENT_ID")
    oidc_client_secret: str | None = Field(default=None, alias="OIDC_CLIENT_SECRET")
    oidc_redirect_uri: str | None = Field(default=None, alias="OIDC_REDIRECT_URI")
    oidc_audience: str | None = Field(default=None, alias="OIDC_AUDIENCE")
    oidc_scopes: str = Field(default="openid profile email", alias="OIDC_SCOPES")
    oidc_allow_insecure_localhost: bool = Field(
        default=False, alias="OIDC_ALLOW_INSECURE_LOCALHOST"
    )
    auth_post_login_redirect: str = Field(
        default="http://localhost:5175/devops/dashboard",
        alias="AUTH_POST_LOGIN_REDIRECT",
    )
    auth_post_logout_redirect: str = Field(
        default="http://localhost:5175/sign-in",
        alias="AUTH_POST_LOGOUT_REDIRECT",
    )
    auth_cookie_secure: bool = Field(default=True, alias="AUTH_COOKIE_SECURE")
    auth_throttle_enabled: bool = Field(default=False, alias="AUTH_THROTTLE_ENABLED")
    identity_invitation_expiry_hours: int = Field(
        default=72, ge=1, le=168, alias="IDENTITY_INVITATION_EXPIRY_HOURS"
    )
    auth_throttle_window_seconds: int = Field(
        default=600, ge=1, le=3600, alias="AUTH_THROTTLE_WINDOW_SECONDS"
    )
    auth_login_limit: int = Field(default=20, ge=1, alias="AUTH_LOGIN_LIMIT")
    auth_callback_limit: int = Field(default=30, ge=1, alias="AUTH_CALLBACK_LIMIT")
    auth_trusted_proxy_cidrs: str = Field(
        default="", alias="AUTH_TRUSTED_PROXY_CIDRS"
    )
    auth_session_idle_seconds: int = Field(
        default=1800, ge=60, alias="AUTH_SESSION_IDLE_SECONDS"
    )
    auth_session_activity_write_seconds: int = Field(
        default=300, ge=1, alias="AUTH_SESSION_ACTIVITY_WRITE_SECONDS"
    )
    demo_auth_enabled: bool = Field(default=False, alias="DEMO_AUTH_ENABLED")
    demo_auth_session_seconds: int = Field(
        default=28_800, ge=300, le=28_800, alias="DEMO_AUTH_SESSION_SECONDS"
    )

    @model_validator(mode="after")
    def validate_demo_auth_environment(self) -> "Settings":
        environment = self.deployment_environment.strip().casefold()
        if self.demo_auth_enabled and environment in {"prod", "production"}:
            raise ValueError("DEMO_AUTH_ENABLED is prohibited in production")
        if self.demo_auth_enabled and not self.auth_enabled:
            raise ValueError("DEMO_AUTH_ENABLED requires AUTH_ENABLED")
        return self


settings = Settings()
