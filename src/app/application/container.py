from dataclasses import dataclass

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


@dataclass(frozen=True, slots=True)
class ApplicationContainer:
    projects: ProjectService
    repositories: RepositoryConnectionService
    pipelines: PipelineService
    pipeline_configs: PipelineConfigService
    pipeline_runs: PipelineRunService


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
        pipeline_configs=PipelineConfigService(configs, definitions, pipelines),
        pipeline_runs=PipelineRunService(runs, pipelines, configs, definitions),
    )
