from dataclasses import dataclass, field
from typing import Any

import httpx

from app.core.config import settings
from app.core.security import CredentialCipher
from app.crud.memory import (
    InMemoryCredentialStore,
    InMemoryPipelineComponentRepository,
    InMemoryPipelineConfigRepository,
    InMemoryPipelineRepository,
    InMemoryPipelineRunRepository,
    InMemoryPipelineTriggerRepository,
    InMemoryProjectRepository,
    InMemoryRepositoryStore,
    InMemoryResolvedDefinitionRepository,
)
from app.crud.memory_azure import (
    InMemoryAzureConnectionStore,
    InMemoryAzureRunnerBindingStore,
)
from app.crud.memory_deployment import InMemoryDeploymentStore
from app.crud.memory_execution import InMemoryExecutionQueueStore
from app.crud.memory_release import InMemoryReleaseStore
from app.services import (
    PipelineComponentService,
    PipelineConfigService,
    PipelineRunService,
    PipelineService,
    ProjectService,
)
from app.services.artifact_service import RunArtifactService
from app.services.azure_connection_service import AzureConnectionService
from app.services.azure_runner_binding_service import AzureRunnerBindingService
from app.services.deployment_service import DeploymentConfigurationService
from app.services.execution import LocalCommandExecutor, LocalRunWorkspace
from app.services.execution.actions import (
    ActionRegistry,
    AzureContainerAppDeployAction,
    ContainerBuildAction,
    RegistryPublishAction,
    SourceCheckoutAction,
)
from app.services.execution.engine import (
    PipelineExecutionEngine,
    PipelineExecutionService,
)
from app.services.execution.locks import LocalDeploymentTargetLock
from app.services.execution_queue_service import ExecutionQueueService
from app.services.integrations.azure_provider import AzureRestDiscovery
from app.services.integrations.git_providers import HttpGitProviderValidator
from app.services.local_pipeline_service import LocalPipelineRunService
from app.services.release_service import ReleaseService
from app.services.repository_service import (
    PipelineDirectory,
    RepositoryIntegrationService,
)
from app.services.resolvers import StandardTemplateResolver
from app.services.trigger_service import PipelineTriggerService
from app.services.webhook_service import GitHubWebhookService


@dataclass(frozen=True, slots=True)
class ApplicationContainer:
    """Every service the API routes use. Tests may wire only the ones they
    exercise; the builders below always wire all of them."""

    projects: ProjectService | None = None
    pipelines: PipelineService | None = None
    pipeline_configs: PipelineConfigService | None = None
    pipeline_components: PipelineComponentService | None = None
    pipeline_runs: PipelineRunService | None = None
    pipeline_execution: PipelineExecutionService | None = None
    repository_integrations: RepositoryIntegrationService | None = None
    pipeline_triggers: PipelineTriggerService | None = None
    local_pipeline_runs: LocalPipelineRunService | None = None
    github_webhooks: GitHubWebhookService | None = None
    run_artifacts: RunArtifactService | None = None
    azure_connections: AzureConnectionService | None = None
    azure_runner_bindings: AzureRunnerBindingService | None = None
    deployments: DeploymentConfigurationService | None = None
    execution_queue: ExecutionQueueService | None = None
    releases: ReleaseService | None = None
    # Resources (HTTP clients) closed on application shutdown.
    resources: tuple[Any, ...] = field(default_factory=tuple)

    def close(self) -> None:
        for resource in self.resources:
            resource.close()


def _build(
    projects,
    pipelines,
    configs,
    components,
    definitions,
    runs,
    credentials,
    repositories,
    triggers,
    azure_connection_store,
    azure_runner_binding_store,
    deployment_store,
    execution_queue_store,
    release_store,
    deployment_locks=None,
) -> ApplicationContainer:
    provider_client = httpx.Client(
        timeout=httpx.Timeout(settings.upstream_timeout_seconds)
    )
    repository_integrations = RepositoryIntegrationService(
        PipelineDirectory(pipelines),
        credentials,
        repositories,
        CredentialCipher(settings.credential_encryption_key),
        HttpGitProviderValidator(provider_client),
    )
    azure_provider = AzureRestDiscovery(
        provider_client,
        management_endpoint=settings.azure_management_endpoint,
        allow_local_cli=settings.azure_allow_local_cli_auth,
        federated_token_file=settings.azure_federated_token_file,
    )
    azure_connections = AzureConnectionService(
        azure_connection_store,
        azure_provider,
    )
    azure_runner_bindings = AzureRunnerBindingService(
        azure_runner_binding_store,
        azure_connections,
        azure_provider,
        execution_enabled=settings.azure_runner_execution_enabled,
    )
    deployments = DeploymentConfigurationService(deployment_store, azure_connections)
    project_service = ProjectService(projects)
    pipeline_service = PipelineService(pipelines, projects)
    config_service = PipelineConfigService(
        configs, definitions, pipelines, StandardTemplateResolver()
    )
    component_service = PipelineComponentService(components, pipelines)
    run_service = PipelineRunService(runs, pipelines, configs, definitions)
    actions = ActionRegistry()
    actions.register("source.checkout@1", SourceCheckoutAction(repository_integrations))
    actions.register(
        "container.build@1",
        ContainerBuildAction(
            settings.docker_workspace_volume,
            settings.acr_login_server,
            settings.acr_repository,
        ),
    )
    actions.register(
        "registry.publish@1",
        RegistryPublishAction(settings.acr_login_server, settings.acr_repository),
    )
    actions.register(
        "azure.container-app.deploy@1",
        AzureContainerAppDeployAction(
            settings.azure_resource_group,
            settings.azure_container_app_name,
            settings.application_health_url,
        ),
    )
    workspace = LocalRunWorkspace(settings.pipeline_workspace_root)
    deployment_locks = deployment_locks or LocalDeploymentTargetLock()
    execution_service = PipelineExecutionService(
        runs,
        PipelineExecutionEngine(
            LocalCommandExecutor(
                settings.docker_workspace_volume,
                settings.pipeline_executor_capture_max_bytes,
                settings.trivy_db_cache_volume,
            ),
            workspace,
            actions,
            deployment_locks,
            settings.pipeline_log_batch_size,
            settings.pipeline_log_flush_interval_seconds,
            settings.pipeline_log_batch_max_bytes,
            settings.pipeline_step_log_max_bytes,
            settings.pipeline_log_preview_max_bytes,
        ),
        settings.pipeline_max_concurrent_runs,
        workspace,
        settings.pipeline_cleanup_after_run,
    )
    local_runs = LocalPipelineRunService(
        repository_integrations,
        component_service,
        config_service,
        run_service,
    )
    execution_queue = ExecutionQueueService(
        execution_queue_store,
        lease_seconds=settings.execution_job_lease_seconds,
        per_tenant_limit=settings.execution_tenant_concurrency,
        max_attempts=settings.execution_job_max_attempts,
        retry_delay_seconds=settings.execution_job_retry_delay_seconds,
    )
    releases = ReleaseService(
        release_store,
        run_service,
        pipeline_service,
        project_service,
        repository_integrations,
        RunArtifactService(runs, settings.pipeline_workspace_root),
        deployments,
    )
    return ApplicationContainer(
        projects=project_service,
        pipelines=pipeline_service,
        pipeline_configs=config_service,
        pipeline_components=component_service,
        pipeline_runs=run_service,
        pipeline_execution=execution_service,
        repository_integrations=repository_integrations,
        pipeline_triggers=PipelineTriggerService(
            PipelineDirectory(pipelines),
            repositories,
            triggers,
            repository_integrations,
            CredentialCipher(settings.credential_encryption_key),
        ),
        local_pipeline_runs=local_runs,
        github_webhooks=GitHubWebhookService(
            triggers,
            repositories,
            CredentialCipher(settings.credential_encryption_key),
            local_runs,
        ),
        run_artifacts=RunArtifactService(runs, settings.pipeline_workspace_root),
        azure_connections=azure_connections,
        azure_runner_bindings=azure_runner_bindings,
        deployments=deployments,
        execution_queue=execution_queue,
        releases=releases,
        resources=(provider_client,),
    )


def build_development_container() -> ApplicationContainer:
    """In-memory stores: nothing survives a restart. USE_DATABASE=false."""
    return _build(
        InMemoryProjectRepository(),
        InMemoryPipelineRepository(),
        InMemoryPipelineConfigRepository(),
        InMemoryPipelineComponentRepository(),
        InMemoryResolvedDefinitionRepository(),
        InMemoryPipelineRunRepository(),
        InMemoryCredentialStore(),
        InMemoryRepositoryStore(),
        InMemoryPipelineTriggerRepository(),
        InMemoryAzureConnectionStore(),
        InMemoryAzureRunnerBindingStore(),
        InMemoryDeploymentStore(),
        InMemoryExecutionQueueStore(),
        InMemoryReleaseStore(),
    )


def build_production_container() -> ApplicationContainer:
    """PostgreSQL-backed stores."""
    from app.crud.crud_azure import (
        SqlAzureConnectionStore,
        SqlAzureRunnerBindingStore,
    )
    from app.crud.crud_component import SqlPipelineComponentRepository
    from app.crud.crud_deployment import SqlDeploymentStore
    from app.crud.crud_execution import SqlExecutionQueueStore
    from app.crud.crud_pipeline import (
        SqlPipelineConfigRepository,
        SqlPipelineRepository,
        SqlResolvedDefinitionRepository,
    )
    from app.crud.crud_project import SqlProjectRepository
    from app.crud.crud_release import SqlReleaseStore
    from app.crud.crud_repository import SqlCredentialStore, SqlRepositoryStore
    from app.crud.crud_run import SqlPipelineRunRepository
    from app.crud.crud_trigger import SqlPipelineTriggerRepository
    from app.db.session import SessionFactory, SessionLocal, engine
    from app.services.execution.locks import PostgresDeploymentTargetLock

    return _build(
        SqlProjectRepository(SessionLocal),
        SqlPipelineRepository(SessionLocal),
        SqlPipelineConfigRepository(SessionLocal),
        SqlPipelineComponentRepository(SessionLocal),
        SqlResolvedDefinitionRepository(SessionLocal),
        SqlPipelineRunRepository(
            SessionFactory,
            settings.pipeline_run_log_max_bytes,
            settings.pipeline_step_log_max_bytes,
            settings.pipeline_log_detail_max_entries,
        ),
        SqlCredentialStore(SessionLocal),
        SqlRepositoryStore(SessionLocal),
        SqlPipelineTriggerRepository(SessionLocal),
        SqlAzureConnectionStore(SessionLocal),
        SqlAzureRunnerBindingStore(SessionLocal),
        SqlDeploymentStore(SessionLocal),
        SqlExecutionQueueStore(SessionFactory),
        SqlReleaseStore(SessionFactory),
        PostgresDeploymentTargetLock(engine),
    )
