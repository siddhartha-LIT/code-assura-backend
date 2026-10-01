from dataclasses import dataclass
from pathlib import Path

from cryptography.fernet import Fernet

from app.adapters.execution import LocalProcessExecutor, LocalRunWorkspace
from app.adapters.memory.repositories import (
    InMemoryPipelineComponentRepository,
    InMemoryPipelineConfigRepository,
    InMemoryPipelineRepository,
    InMemoryPipelineRunRepository,
    InMemoryProjectRepository,
    InMemoryRepositoryConnectionRepository,
    InMemoryRepositoryCredentialRepository,
    InMemoryResolvedDefinitionRepository,
)
from app.application.credential_encryption import CredentialCipher
from app.application.execution import PipelineExecutionEngine, PipelineExecutionService
from app.application.repository_integrations import RepositoryIntegrationService
from app.application.repository_providers import RepositoryProviderValidator
from app.application.resolvers import StandardTemplateResolver
from app.application.services import (
    PipelineComponentService,
    PipelineConfigService,
    PipelineRunService,
    PipelineService,
    ProjectService,
    RepositoryConnectionService,
)


@dataclass(frozen=True, slots=True)
class ApplicationContainer:
    projects: ProjectService
    repositories: RepositoryConnectionService
    pipelines: PipelineService
    pipeline_configs: PipelineConfigService
    pipeline_components: PipelineComponentService
    pipeline_runs: PipelineRunService
    pipeline_execution: PipelineExecutionService | None = None
    repository_integrations: RepositoryIntegrationService | None = None


def build_development_container() -> ApplicationContainer:
    """Wire volatile adapters explicitly; production persistence is not Task 2."""
    projects = InMemoryProjectRepository()
    repositories = InMemoryRepositoryConnectionRepository()
    credentials = InMemoryRepositoryCredentialRepository()
    pipelines = InMemoryPipelineRepository()
    configs = InMemoryPipelineConfigRepository()
    components = InMemoryPipelineComponentRepository()
    definitions = InMemoryResolvedDefinitionRepository()
    runs = InMemoryPipelineRunRepository()
    return ApplicationContainer(
        projects=ProjectService(projects),
        repositories=RepositoryConnectionService(repositories, pipelines),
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
        repository_integrations=RepositoryIntegrationService(
            pipelines,
            credentials,
            repositories,
            CredentialCipher(Fernet.generate_key().decode("ascii")),
            RepositoryProviderValidator(),
        ),
    )


def build_production_container() -> ApplicationContainer:
    """Wire database adapters explicitly for production use."""
    from app.adapters.database.database import SessionLocal
    from app.adapters.database.sql_components import SqlPipelineComponentRepository
    from app.adapters.database.sql_pipelines import (
        SqlPipelineConfigRepository,
        SqlPipelineRepository,
        SqlResolvedDefinitionRepository,
    )
    from app.adapters.database.sql_projects import SqlProjectRepository
    from app.adapters.database.sql_repositories import (
        SqlRepositoryConnectionRepository,
        SqlRepositoryCredentialRepository,
    )
    from app.adapters.database.sql_runs import SqlPipelineRunRepository
    from app.config import settings

    projects = SqlProjectRepository(SessionLocal)
    repositories = SqlRepositoryConnectionRepository(SessionLocal)
    credentials = SqlRepositoryCredentialRepository(SessionLocal)
    pipelines = SqlPipelineRepository(SessionLocal)
    configs = SqlPipelineConfigRepository(SessionLocal)
    components = SqlPipelineComponentRepository(SessionLocal)
    definitions = SqlResolvedDefinitionRepository(SessionLocal)
    runs = SqlPipelineRunRepository(SessionLocal)

    return ApplicationContainer(
        projects=ProjectService(projects),
        repositories=RepositoryConnectionService(repositories, pipelines),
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
        repository_integrations=RepositoryIntegrationService(
            pipelines,
            credentials,
            repositories,
            CredentialCipher(settings.credential_encryption_key),
            RepositoryProviderValidator(),
        ),
    )
