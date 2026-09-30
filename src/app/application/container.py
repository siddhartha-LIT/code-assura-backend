from dataclasses import dataclass
from pathlib import Path

from app.adapters.execution import LocalProcessExecutor, LocalRunWorkspace
from app.adapters.memory.repositories import (
    InMemoryPipelineConfigRepository,
    InMemoryPipelineRepository,
    InMemoryPipelineRunRepository,
    InMemoryProjectRepository,
    InMemoryRepositoryConnectionRepository,
    InMemoryResolvedDefinitionRepository,
)
from app.application.services import (
    PipelineConfigService,
    PipelineRunService,
    PipelineService,
    ProjectService,
    RepositoryConnectionService,
)
from app.application.execution import PipelineExecutionEngine, PipelineExecutionService
from app.application.resolvers import StandardTemplateResolver


@dataclass(frozen=True, slots=True)
class ApplicationContainer:
    projects: ProjectService
    repositories: RepositoryConnectionService
    pipelines: PipelineService
    pipeline_configs: PipelineConfigService
    pipeline_runs: PipelineRunService
    pipeline_execution: PipelineExecutionService | None = None


def build_development_container() -> ApplicationContainer:
    """Wire volatile adapters explicitly; production persistence is not Task 2."""
    projects = InMemoryProjectRepository()
    repositories = InMemoryRepositoryConnectionRepository()
    pipelines = InMemoryPipelineRepository()
    configs = InMemoryPipelineConfigRepository()
    definitions = InMemoryResolvedDefinitionRepository()
    runs = InMemoryPipelineRunRepository()
    return ApplicationContainer(
        projects=ProjectService(projects),
        repositories=RepositoryConnectionService(repositories, projects),
        pipelines=PipelineService(pipelines, repositories),
        pipeline_configs=PipelineConfigService(
            configs,
            definitions,
            pipelines,
            StandardTemplateResolver(),
        ),
        pipeline_runs=PipelineRunService(runs, pipelines, configs, definitions),
        pipeline_execution=PipelineExecutionService(
            runs,
            PipelineExecutionEngine(
                LocalProcessExecutor(),
                LocalRunWorkspace(Path(".pipeline-workspaces")),
            ),
        ),
    )


def build_production_container() -> ApplicationContainer:
    """Wire database adapters explicitly for production use."""
    from app.adapters.database.database import SessionLocal
    from app.adapters.database.sql_projects import SqlProjectRepository
    from app.adapters.database.sql_repositories import SqlRepositoryConnectionRepository
    from app.adapters.database.sql_pipelines import SqlPipelineRepository, SqlPipelineConfigRepository, SqlResolvedDefinitionRepository
    from app.adapters.database.sql_runs import SqlPipelineRunRepository

    projects = SqlProjectRepository(SessionLocal)
    repositories = SqlRepositoryConnectionRepository(SessionLocal)
    pipelines = SqlPipelineRepository(SessionLocal)
    configs = SqlPipelineConfigRepository(SessionLocal)
    definitions = SqlResolvedDefinitionRepository(SessionLocal)
    runs = SqlPipelineRunRepository(SessionLocal)

    return ApplicationContainer(
        projects=ProjectService(projects),
        repositories=RepositoryConnectionService(repositories, projects),
        pipelines=PipelineService(pipelines, repositories),
        pipeline_configs=PipelineConfigService(
            configs,
            definitions,
            pipelines,
            StandardTemplateResolver(),
        ),
        pipeline_runs=PipelineRunService(runs, pipelines, configs, definitions),
        pipeline_execution=PipelineExecutionService(
            runs,
            PipelineExecutionEngine(
                LocalProcessExecutor(),
                LocalRunWorkspace(Path(".pipeline-workspaces")),
            ),
        ),
    )
