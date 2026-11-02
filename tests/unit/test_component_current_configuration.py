from app.crud.memory import (
    InMemoryPipelineComponentRepository,
    InMemoryPipelineRepository,
)
from app.domain.common.identifiers import new_entity_id
from app.domain.pipelines.components import (
    ArtifactType,
    ComponentFramework,
    ComponentLanguage,
    ComponentType,
    DatabaseType,
    MigrationTool,
)
from app.domain.pipelines.models import Pipeline
from app.services.component_service import PipelineComponentService


def test_component_configuration_edit_preserves_current_component_id():
    pipelines = InMemoryPipelineRepository()
    pipeline = Pipeline(project_id=new_entity_id(), name="api")
    pipelines.add(pipeline)
    components = InMemoryPipelineComponentRepository()
    service = PipelineComponentService(components, pipelines)

    first = service.create(
        pipeline.id,
        ComponentType.BACKEND,
        ComponentLanguage.PYTHON,
        ComponentFramework.FASTAPI,
        ArtifactType.OCI_CONTAINER,
        DatabaseType.POSTGRESQL,
        MigrationTool.ALEMBIC,
        "3.11",
    )
    updated = service.create(
        pipeline.id,
        ComponentType.BACKEND,
        ComponentLanguage.PYTHON,
        ComponentFramework.FASTAPI,
        ArtifactType.OCI_CONTAINER,
        DatabaseType.POSTGRESQL,
        MigrationTool.ALEMBIC,
        "3.12",
    )
    items, total = service.list(pipeline.id, 0, 100)

    assert updated.id == first.id
    assert updated.language_version == "3.12"
    assert total == 1
    assert items == (updated,)
