from dataclasses import dataclass, field
from typing import Any

import httpx

from app.core.config import settings
from app.core.exceptions import OperationNotReadyError
from app.core.security import CredentialCipher
from app.crud.crud_governance import InMemoryGovernanceStore
from app.crud.crud_security import InMemorySecurityFindingStore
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
from app.crud.memory_project_delivery import InMemoryProjectDeliveryStore
from app.crud.memory_release import InMemoryReleaseStore
from app.crud.memory_runner import InMemoryRunnerRegistrationStore
from app.services import (
    PipelineComponentService,
    PipelineConfigService,
    PipelineRunService,
    PipelineService,
    ProjectService,
)
from app.services.approval_notification_service import OutlookApprovalNotifier
from app.services.artifact_service import RunArtifactService
from app.services.azure_connection_service import AzureConnectionService
from app.services.azure_container_apps_deployment import (
    AzureContainerAppsDeploymentAdapter,
)
from app.services.azure_runner_binding_service import AzureRunnerBindingService
from app.services.deployment_service import DeploymentConfigurationService
from app.services.execution import (
    DockerOnlyCommandExecutor,
    LocalCommandExecutor,
    LocalRunWorkspace,
)
from app.services.execution.actions import (
    AcrRegistryPublishAction,
    AcrTaskBuildAction,
    ActionRegistry,
    AzureContainerAppDeployAction,
    ContainerBuildAction,
    ContainerSourceCheckoutAction,
    RegistryPublishAction,
    SourceCheckoutAction,
)
from app.services.execution.engine import (
    PipelineExecutionEngine,
    PipelineExecutionService,
)
from app.services.execution.evidence_actions import SupplyChainEvidenceAction
from app.services.execution.locks import LocalDeploymentTargetLock
from app.services.execution_queue_service import ExecutionQueueService
from app.services.governance_service import GovernanceService
from app.services.integrations.azure_provider import AzureRestDiscovery
from app.services.integrations.git_providers import HttpGitProviderValidator
from app.services.local_pipeline_service import LocalPipelineRunService
from app.services.monitoring_logs import LokiLogQueryService
from app.services.monitoring_telemetry import (
    AzureContainerAppsTelemetryProvider,
    CompositeLiveTelemetryProvider,
    LocalHealthTelemetryProvider,
)
from app.services.performance_service import PerformanceService
from app.services.project_delivery_service import ProjectDeliveryService
from app.services.release_service import ReleaseService
from app.services.repository_service import (
    PipelineDirectory,
    RepositoryIntegrationService,
)
from app.services.resolvers import StandardTemplateResolver
from app.services.runner_readiness_service import RunnerReadinessService
from app.services.security_service import SecurityIngestionService, SecurityQueryService
from app.services.simulated_project_deployment import SimulatedProjectDeploymentAdapter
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
    runner_readiness: RunnerReadinessService | None = None
    project_delivery: ProjectDeliveryService | None = None
    security: SecurityQueryService | None = None
    performance: PerformanceService | None = None
    monitoring_telemetry: Any | None = None
    monitoring_logs: Any | None = None
    governance: GovernanceService | None = None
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
    runner_registration_store,
    project_delivery_store,
    security_store,
    governance_store,
    performance_session_factory=None,
    deployment_locks=None,
    safe_local_worker: bool = False,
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
        cli_process_timeout_seconds=settings.azure_cli_process_timeout_seconds,
        federated_token_file=settings.azure_federated_token_file,
        service_principal_client_id=settings.azure_service_principal_client_id,
        client_secret_file=settings.azure_client_secret_file,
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
    security_ingestion = SecurityIngestionService(
        security_store, settings.security_scan_retention_days
    )
    security_query = SecurityQueryService(
        security_store, projects, pipelines, run_service
    )
    governance = GovernanceService(governance_store, project_service, security_query)
    performance = (
        PerformanceService(
            performance_session_factory,
            allowed_hosts=tuple(
                item.strip()
                for item in settings.performance_allowed_hosts.split(",")
                if item.strip()
            ),
            log_limit=settings.performance_log_max_bytes,
            evidence_max_age_seconds=settings.performance_evidence_max_age_seconds,
        )
        if performance_session_factory is not None
        else None
    )
    actions = ActionRegistry()

    def resolve_component_registry(pipeline_id):
        pipeline = pipeline_service.get(pipeline_id)
        project = project_service.get(pipeline.project_id)
        if project.organization_id is None:
            raise OperationNotReadyError(
                "pipeline project has no organization ownership"
            )
        component_items, _ = component_service.list(pipeline.id, 0, 1000)
        if not component_items:
            raise OperationNotReadyError("pipeline has no component configuration")
        component = component_items[-1]
        bindings = project_delivery_store.list_registry_bindings(
            project.organization_id, project.id
        )
        binding = next(
            (item for item in bindings if item.component_id == component.id), None
        )
        if binding is None:
            raise OperationNotReadyError("component has no authorized registry binding")
        return {
            "azure_connection_id": str(binding.azure_connection_id),
            "subscription_id": binding.subscription_id,
            "registry_resource_id": binding.registry_resource_id,
            "login_server": binding.login_server,
            "image_repository": binding.image_repository,
            "publish_mode": binding.publish_mode,
        }

    if safe_local_worker:
        isolated_executor = DockerOnlyCommandExecutor(
            settings.docker_workspace_volume,
            settings.pipeline_executor_capture_max_bytes,
            settings.trivy_db_cache_volume,
            cpu_limit=settings.local_docker_cpu_limit,
            memory_limit=settings.local_docker_memory_limit,
            pids_limit=settings.local_docker_pids_limit,
            user=settings.local_docker_user,
            default_timeout_seconds=settings.docker_command_timeout_seconds,
            acr_subscription_id=settings.acr_subscription_id,
            acr_login_server=settings.acr_login_server,
        )
        command_executor = isolated_executor
        actions.register(
            "source.checkout@1",
            ContainerSourceCheckoutAction(
                repository_integrations,
                isolated_executor,
                settings.local_docker_source_image,
            ),
        )
        actions.register(
            "container.build@1",
            AcrTaskBuildAction(
                settings.acr_subscription_id,
                settings.acr_login_server,
                settings.acr_repository,
                settings.docker_command_timeout_seconds,
                registry_resolver=resolve_component_registry,
            ),
        )
        actions.register(
            "registry.publish@1",
            AcrRegistryPublishAction(
                settings.acr_subscription_id,
                settings.acr_login_server,
                settings.acr_repository,
                settings.docker_command_timeout_seconds,
                registry_resolver=resolve_component_registry,
            ),
        )
        # CI never deploys. Preserve the original DEV cards as honest skipped
        # steps until an authorized CD execution owns deployment.
        actions.register(
            "azure.container-app.deploy@1",
            AzureContainerAppDeployAction(None, None, None),
        )
    else:
        command_executor = LocalCommandExecutor(
            settings.docker_workspace_volume,
            settings.pipeline_executor_capture_max_bytes,
            settings.trivy_db_cache_volume,
        )
        actions.register(
            "source.checkout@1", SourceCheckoutAction(repository_integrations)
        )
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
    actions.register(
        "supply-chain.evidence@1",
        SupplyChainEvidenceAction(
            command_executor,
            cosign_enabled=settings.pipeline_cosign_enabled,
        ),
    )
    workspace = LocalRunWorkspace(settings.pipeline_workspace_root)
    deployment_locks = deployment_locks or LocalDeploymentTargetLock()
    execution_service = PipelineExecutionService(
        runs,
        PipelineExecutionEngine(
            command_executor,
            workspace,
            actions,
            deployment_locks,
            settings.pipeline_log_batch_size,
            settings.pipeline_log_flush_interval_seconds,
            settings.pipeline_log_batch_max_bytes,
            settings.pipeline_step_log_max_bytes,
            settings.pipeline_log_preview_max_bytes,
            security_ingestion.ingest_step,
        ),
        settings.pipeline_max_concurrent_runs,
        workspace,
        settings.pipeline_cleanup_after_run,
        isolated_executor.cleanup_run if safe_local_worker else None,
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
    project_deployment_adapter = (
        AzureContainerAppsDeploymentAdapter(
            azure_connections,
            azure_provider,
            poll_interval_seconds=settings.project_deployment_poll_interval_seconds,
            timeout_seconds=settings.project_deployment_timeout_seconds,
            approved_write_resource_ids=tuple(
                item.strip()
                for item in settings.project_deployment_approved_resource_ids.split(",")
                if item.strip()
            ),
        )
        if settings.project_deployment_execution_enabled
        else SimulatedProjectDeploymentAdapter()
    )
    project_delivery = ProjectDeliveryService(
        project_delivery_store,
        project_service,
        pipeline_service,
        component_service,
        releases,
        azure_connections,
        deployment_adapter=project_deployment_adapter,
        qaops_hmac_secret=(
            settings.qaops_hmac_secret.get_secret_value()
            if settings.qaops_hmac_secret
            else None
        ),
        approval_notifier=OutlookApprovalNotifier(
            provider_client,
            enabled=settings.approval_email_enabled,
            tenant_id=settings.approval_email_tenant_id,
            client_id=settings.azure_service_principal_client_id,
            client_secret_file=settings.azure_client_secret_file,
            sender=settings.approval_email_sender,
            recipients=tuple(
                item.strip()
                for item in settings.approval_email_recipients.split(",")
                if item.strip()
            ),
            approvals_url=settings.approval_email_approvals_url,
        ),
        performance_gate=performance,
    )
    if performance_session_factory is not None:
        from app.auth.scoped_access import ScopedAccessService

        project_delivery.bind_scoped_access(
            ScopedAccessService(performance_session_factory)
        )
    governance.bind_delivery_service(project_delivery)
    if performance is not None:
        performance.bind_release_source(project_delivery)
    runner_readiness = RunnerReadinessService(
        runner_registration_store,
        provider=settings.execution_runner_provider,
        token=settings.local_docker_worker_token.get_secret_value()
        if settings.local_docker_worker_token
        else None,
        organization_id=settings.local_docker_worker_organization_id,
        ttl_seconds=settings.local_docker_heartbeat_ttl_seconds,
    )
    monitoring_telemetry = CompositeLiveTelemetryProvider(
        LocalHealthTelemetryProvider(
            provider_client,
            sources_json=settings.monitoring_local_health_sources,
            allowed_hosts=tuple(
                item.strip()
                for item in settings.monitoring_local_allowed_hosts.split(",")
                if item.strip()
            ),
            allow_http=settings.monitoring_local_allow_http,
            timeout_seconds=settings.monitoring_probe_timeout_seconds,
            freshness_seconds=settings.monitoring_freshness_seconds,
        ),
        AzureContainerAppsTelemetryProvider(
            azure_connections,
            azure_provider,
            client=provider_client,
            probe_timeout_seconds=settings.monitoring_probe_timeout_seconds,
            freshness_seconds=settings.monitoring_freshness_seconds,
        ),
    )
    governance.bind_readiness_sources(releases, performance, monitoring_telemetry)
    project_delivery.bind_governance_service(governance)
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
        runner_readiness=runner_readiness,
        project_delivery=project_delivery,
        security=security_query,
        performance=performance,
        monitoring_telemetry=monitoring_telemetry,
        monitoring_logs=LokiLogQueryService(provider_client, settings.loki_query_url),
        governance=governance,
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
        InMemoryRunnerRegistrationStore(),
        InMemoryProjectDeliveryStore(),
        InMemorySecurityFindingStore(),
        InMemoryGovernanceStore(),
    )


def build_production_container(
    *, safe_local_worker: bool = False
) -> ApplicationContainer:
    """PostgreSQL-backed stores."""
    from app.crud.crud_azure import (
        SqlAzureConnectionStore,
        SqlAzureRunnerBindingStore,
    )
    from app.crud.crud_component import SqlPipelineComponentRepository
    from app.crud.crud_deployment import SqlDeploymentStore
    from app.crud.crud_execution import SqlExecutionQueueStore
    from app.crud.crud_governance import SqlGovernanceStore
    from app.crud.crud_pipeline import (
        SqlPipelineConfigRepository,
        SqlPipelineRepository,
        SqlResolvedDefinitionRepository,
    )
    from app.crud.crud_project import SqlProjectRepository
    from app.crud.crud_project_delivery import SqlProjectDeliveryStore
    from app.crud.crud_release import SqlReleaseStore
    from app.crud.crud_repository import SqlCredentialStore, SqlRepositoryStore
    from app.crud.crud_run import SqlPipelineRunRepository
    from app.crud.crud_runner import SqlRunnerRegistrationStore
    from app.crud.crud_security import SqlSecurityFindingStore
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
        SqlRunnerRegistrationStore(SessionFactory),
        SqlProjectDeliveryStore(SessionFactory),
        SqlSecurityFindingStore(SessionFactory),
        SqlGovernanceStore(SessionFactory),
        SessionFactory,
        PostgresDeploymentTargetLock(engine),
        safe_local_worker=safe_local_worker,
    )
