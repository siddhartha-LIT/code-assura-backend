from dataclasses import dataclass, field
from pathlib import Path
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
from app.services import (
    PipelineComponentService,
    PipelineConfigService,
    PipelineRunService,
    PipelineService,
    ProjectService,
)
from app.services.execution import LocalProcessExecutor, LocalRunWorkspace
from app.services.execution.engine import (
    PipelineExecutionEngine,
    PipelineExecutionService,
)
from app.services.integrations.git_providers import HttpGitProviderValidator
from app.services.repository_service import (
    PipelineDirectory,
    RepositoryIntegrationService,
)
from app.services.resolvers import StandardTemplateResolver
from app.services.trigger_service import PipelineTriggerService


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
    return ApplicationContainer(
        projects=ProjectService(projects),
        pipelines=PipelineService(pipelines, projects),
        pipeline_configs=PipelineConfigService(
            configs, definitions, pipelines, StandardTemplateResolver()
        ),
        pipeline_components=PipelineComponentService(components, pipelines),
        pipeline_runs=PipelineRunService(runs, pipelines, configs, definitions),
        pipeline_execution=PipelineExecutionService(
            runs,
            PipelineExecutionEngine(
                LocalProcessExecutor(),
                LocalRunWorkspace(Path(".pipeline-workspaces")),
            ),
        ),
        repository_integrations=repository_integrations,
        pipeline_triggers=PipelineTriggerService(
            PipelineDirectory(pipelines),
            repositories,
            triggers,
            repository_integrations,
            CredentialCipher(settings.credential_encryption_key),
        ),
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
    )


def build_production_container() -> ApplicationContainer:
    """PostgreSQL-backed stores."""
    from app.crud.crud_component import SqlPipelineComponentRepository
    from app.crud.crud_pipeline import (
        SqlPipelineConfigRepository,
        SqlPipelineRepository,
        SqlResolvedDefinitionRepository,
    )
    from app.crud.crud_project import SqlProjectRepository
    from app.crud.crud_repository import SqlCredentialStore, SqlRepositoryStore
    from app.crud.crud_run import SqlPipelineRunRepository
    from app.crud.crud_trigger import SqlPipelineTriggerRepository
    from app.db.session import SessionLocal

    return _build(
        SqlProjectRepository(SessionLocal),
        SqlPipelineRepository(SessionLocal),
        SqlPipelineConfigRepository(SessionLocal),
        SqlPipelineComponentRepository(SessionLocal),
        SqlResolvedDefinitionRepository(SessionLocal),
        SqlPipelineRunRepository(SessionLocal),
        SqlCredentialStore(SessionLocal),
        SqlRepositoryStore(SessionLocal),
        SqlPipelineTriggerRepository(SessionLocal),
    )
