from dataclasses import replace

from app.core.exceptions import (
    ConflictError,
    EntityNotFoundError,
)
from app.domain.common.identifiers import EntityId
from app.domain.pipelines.models import (
    Pipeline,
    PipelineRetentionPolicy,
)
from app.services.ports import (
    PipelineRepositoryPort,
    ProjectRepositoryPort,
)


class PipelineService:
    def __init__(
        self,
        pipelines: PipelineRepositoryPort,
        projects: ProjectRepositoryPort,
    ) -> None:
        self._pipelines = pipelines
        self._projects = projects

    def create(
        self, project_id: EntityId, name: str, description: str = ""
    ) -> Pipeline:
        if self._projects.get(project_id) is None:
            raise EntityNotFoundError("project", project_id)
        if self._pipelines.exists_name(project_id, name):
            raise ConflictError(f"pipeline name already exists: {name}")
        pipeline = Pipeline(project_id=project_id, name=name, description=description)
        self._pipelines.add(pipeline)
        return pipeline

    def get(self, pipeline_id: EntityId) -> Pipeline:
        pipeline = self._pipelines.get(pipeline_id)
        if pipeline is None:
            raise EntityNotFoundError("pipeline", pipeline_id)
        return pipeline

    def list(
        self, project_id: EntityId, offset: int, limit: int
    ) -> tuple[tuple[Pipeline, ...], int]:
        if self._projects.get(project_id) is None:
            raise EntityNotFoundError("project", project_id)
        return self._pipelines.list_by_project(project_id, offset, limit)

    def delete(self, pipeline_id: EntityId) -> None:
        self.get(pipeline_id)
        self._pipelines.delete(pipeline_id)

    def update_retention(
        self, pipeline_id: EntityId, policy: PipelineRetentionPolicy
    ) -> Pipeline:
        pipeline = replace(self.get(pipeline_id), retention_policy=policy)
        self._pipelines.replace(pipeline)
        return pipeline
