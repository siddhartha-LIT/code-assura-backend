"""SQL-backed repository adapters for the Pipelines module.

Covers: Pipeline, PipelineConfigVersion, and ResolvedPipelineDefinition.
"""

import json
from datetime import UTC, datetime

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.domain.common.identifiers import EntityId
from app.domain.pipelines.definitions import (
    BuiltInActionReference,
    ContainerCommand,
    ControlledCommand,
    GroupDefinition,
    ResolvedPipelineDefinition,
    StageDefinition,
    StepDefinition,
)
from app.domain.pipelines.models import (
    Pipeline,
    PipelineConfigVersion,
    PipelineDefinitionMode,
    PipelineRetentionPolicy,
)
from app.models.pipeline import (
    PipelineConfigVersionModel,
    PipelineModel,
    ResolvedDefinitionModel,
)

# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------


def _pipeline_to_domain(row: PipelineModel) -> Pipeline:
    return Pipeline(
        id=EntityId(row.id),
        project_id=EntityId(row.project_id),
        name=row.name,
        description=row.description,
        current_config_version_id=(
            EntityId(row.current_config_version_id)
            if row.current_config_version_id
            else None
        ),
        retention_policy=PipelineRetentionPolicy(
            enabled=row.retention_enabled,
            keep_days=row.retention_keep_days,
            keep_last_runs=row.retention_keep_last_runs,
            log_retention_days=row.retention_log_days,
            artifact_retention_days=row.retention_artifact_days,
        ),
        created_at=row.created_at,
    )


def _pipeline_to_row(pipeline: Pipeline) -> PipelineModel:
    return PipelineModel(
        id=str(pipeline.id),
        project_id=str(pipeline.project_id),
        name=pipeline.name,
        description=pipeline.description,
        current_config_version_id=(
            str(pipeline.current_config_version_id)
            if pipeline.current_config_version_id
            else None
        ),
        retention_enabled=pipeline.retention_policy.enabled,
        retention_keep_days=pipeline.retention_policy.keep_days,
        retention_keep_last_runs=pipeline.retention_policy.keep_last_runs,
        retention_log_days=pipeline.retention_policy.log_retention_days,
        retention_artifact_days=pipeline.retention_policy.artifact_retention_days,
        created_at=pipeline.created_at,
    )


class SqlPipelineRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, pipeline: Pipeline) -> None:
        self._session.add(_pipeline_to_row(pipeline))
        self._session.commit()

    def replace(self, pipeline: Pipeline) -> None:
        row = self._session.get(PipelineModel, str(pipeline.id))
        if row:
            row.name = pipeline.name
            row.description = pipeline.description
            row.current_config_version_id = (
                str(pipeline.current_config_version_id)
                if pipeline.current_config_version_id
                else None
            )
            row.retention_enabled = pipeline.retention_policy.enabled
            row.retention_keep_days = pipeline.retention_policy.keep_days
            row.retention_keep_last_runs = pipeline.retention_policy.keep_last_runs
            row.retention_log_days = pipeline.retention_policy.log_retention_days
            row.retention_artifact_days = (
                pipeline.retention_policy.artifact_retention_days
            )
            self._session.commit()

    def get(self, pipeline_id: EntityId) -> Pipeline | None:
        row = (
            self._session.query(PipelineModel)
            .filter(
                PipelineModel.id == str(pipeline_id),
                PipelineModel.deleted_at.is_(None),
            )
            .one_or_none()
        )
        return _pipeline_to_domain(row) if row else None

    def list_by_project(
        self, project_id: EntityId, offset: int, limit: int
    ) -> tuple[tuple[Pipeline, ...], int]:
        query = self._session.query(PipelineModel).filter(
            PipelineModel.project_id == str(project_id),
            PipelineModel.deleted_at.is_(None),
        )
        total = query.count()
        rows = query.offset(offset).limit(limit).all()
        return tuple(_pipeline_to_domain(r) for r in rows), total

    def exists_name(self, project_id: EntityId, name: str) -> bool:
        normalized = name.strip().lower()
        return (
            self._session.query(PipelineModel)
            .filter(
                PipelineModel.project_id == str(project_id),
                PipelineModel.name.ilike(normalized),
                PipelineModel.deleted_at.is_(None),
            )
            .first()
            is not None
        )

    def delete(self, pipeline_id: EntityId) -> None:
        row = (
            self._session.query(PipelineModel)
            .filter(
                PipelineModel.id == str(pipeline_id),
                PipelineModel.deleted_at.is_(None),
            )
            .one_or_none()
        )
        if row is not None:
            row.deleted_at = datetime.now(UTC)
            self._session.commit()


# ---------------------------------------------------------------------------
# PipelineConfigVersion
# ---------------------------------------------------------------------------


def _config_to_domain(row: PipelineConfigVersionModel) -> PipelineConfigVersion:
    return PipelineConfigVersion(
        id=EntityId(row.id),
        pipeline_id=EntityId(row.pipeline_id),
        version=row.version,
        definition_mode=PipelineDefinitionMode(row.definition_mode),
        canonical_definition=row.canonical_definition,
        content_hash=row.content_hash,
        schema_version=row.schema_version,
        created_at=row.created_at,
    )


def _config_to_row(config: PipelineConfigVersion) -> PipelineConfigVersionModel:
    return PipelineConfigVersionModel(
        id=str(config.id),
        pipeline_id=str(config.pipeline_id),
        version=config.version,
        definition_mode=config.definition_mode.value,
        canonical_definition=config.canonical_definition,
        content_hash=config.content_hash,
        schema_version=config.schema_version,
        created_at=config.created_at,
    )


class SqlPipelineConfigRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, config: PipelineConfigVersion) -> None:
        self._session.add(_config_to_row(config))
        self._session.commit()

    def get(self, config_id: EntityId) -> PipelineConfigVersion | None:
        row = self._session.get(PipelineConfigVersionModel, str(config_id))
        return _config_to_domain(row) if row else None

    def list_by_pipeline(
        self, pipeline_id: EntityId, offset: int, limit: int
    ) -> tuple[tuple[PipelineConfigVersion, ...], int]:
        query = (
            self._session.query(PipelineConfigVersionModel)
            .filter(PipelineConfigVersionModel.pipeline_id == str(pipeline_id))
            .order_by(PipelineConfigVersionModel.version.desc())
        )
        total = (
            self._session.query(PipelineConfigVersionModel)
            .filter(PipelineConfigVersionModel.pipeline_id == str(pipeline_id))
            .count()
        )
        rows = query.offset(offset).limit(limit).all()
        return tuple(_config_to_domain(r) for r in rows), total

    def next_version(self, pipeline_id: EntityId) -> int:
        result = (
            self._session.query(func.max(PipelineConfigVersionModel.version))
            .filter(PipelineConfigVersionModel.pipeline_id == str(pipeline_id))
            .scalar()
        )
        return (result or 0) + 1

    def exists_hash(self, pipeline_id: EntityId, content_hash: str) -> bool:
        return (
            self._session.query(PipelineConfigVersionModel)
            .filter(
                PipelineConfigVersionModel.pipeline_id == str(pipeline_id),
                PipelineConfigVersionModel.content_hash == content_hash,
            )
            .first()
            is not None
        )

    def get_by_hash(
        self, pipeline_id: EntityId, content_hash: str
    ) -> PipelineConfigVersion | None:
        row = (
            self._session.query(PipelineConfigVersionModel)
            .filter(
                PipelineConfigVersionModel.pipeline_id == str(pipeline_id),
                PipelineConfigVersionModel.content_hash == content_hash,
            )
            .first()
        )
        return _config_to_domain(row) if row else None


# ---------------------------------------------------------------------------
# ResolvedPipelineDefinition
# ---------------------------------------------------------------------------


def _serialize_operation(op):
    """Serialize a StepOperation (built-in action or controlled command)."""
    if isinstance(op, BuiltInActionReference):
        return {
            "type": "builtin",
            "action_name": op.action_name,
            "action_version": op.action_version,
            "inputs": dict(op.inputs),
        }
    elif isinstance(op, ControlledCommand):
        return {
            "type": "command",
            "argv": list(op.argv),
            "working_directory": op.working_directory,
            "timeout_seconds": op.timeout_seconds,
        }
    elif isinstance(op, ContainerCommand):
        return {
            "type": "container",
            "image": op.image,
            "argv": list(op.argv),
            "working_directory": op.working_directory,
            "timeout_seconds": op.timeout_seconds,
            "mount_docker_socket": op.mount_docker_socket,
            "shared_cache": op.shared_cache,
            "environment": dict(op.environment),
        }
    raise ValueError(f"Unsupported operation type: {type(op)}")


def _deserialize_operation(data: dict):
    """Deserialize a dict back to a StepOperation."""
    if data["type"] == "builtin":
        return BuiltInActionReference(
            action_name=data["action_name"],
            action_version=data["action_version"],
            inputs=tuple(sorted(data.get("inputs", {}).items())),
        )
    elif data["type"] == "command":
        return ControlledCommand(
            argv=tuple(data["argv"]),
            working_directory=data.get("working_directory"),
            timeout_seconds=data.get("timeout_seconds"),
        )

    elif data["type"] == "container":
        return ContainerCommand(
            image=data["image"],
            argv=tuple(data["argv"]),
            working_directory=data.get("working_directory"),
            timeout_seconds=data.get("timeout_seconds"),
            mount_docker_socket=data.get("mount_docker_socket", False),
            shared_cache=data.get("shared_cache"),
            environment=tuple(sorted(data.get("environment", {}).items())),
        )
    raise ValueError(f"Unknown operation type: {data['type']}")


def _resolved_to_json(definition: ResolvedPipelineDefinition) -> str:
    """Serialize the full resolved definition (stages/steps/operations) to JSON."""
    stages_data = []
    for stage in definition.stages:
        steps_data = []
        for step in stage.steps:
            steps_data.append(
                {
                    "step_id": step.step_id,
                    "name": step.name,
                    "order": step.order,
                    "operation": _serialize_operation(step.operation),
                    "depends_on": list(step.depends_on),
                    "continue_on_error": step.continue_on_error,
                    "if_files_all": list(step.if_files_all),
                    "if_files_none": list(step.if_files_none),
                }
            )
        stages_data.append(
            {
                "stage_id": stage.stage_id,
                "name": stage.name,
                "order": stage.order,
                "steps": steps_data,
                "depends_on": list(stage.depends_on),
                "group_id": stage.group_id,
            }
        )
    groups_data = [
        {
            "group_id": group.group_id,
            "name": group.name,
            "order": group.order,
            "depends_on": list(group.depends_on),
            "stage_ids": [stage.stage_id for stage in group.stages],
        }
        for group in definition.groups
    ]
    return json.dumps(
        {
            "schema_version": definition.schema_version,
            "content_hash": definition.content_hash,
            "stages": stages_data,
            "groups": groups_data,
        }
    )


def _resolved_from_json(
    definition_id: str, config_version_id: str, data_str: str
) -> ResolvedPipelineDefinition:
    """Deserialize JSON back to a ResolvedPipelineDefinition domain object."""
    data = json.loads(data_str)
    stages = []
    for stage_data in data["stages"]:
        steps = tuple(
            StepDefinition(
                step_id=s["step_id"],
                name=s["name"],
                order=s["order"],
                operation=_deserialize_operation(s["operation"]),
                depends_on=tuple(s.get("depends_on", ())),
                continue_on_error=s.get("continue_on_error", False),
                if_files_all=tuple(s.get("if_files_all", ())),
                if_files_none=tuple(s.get("if_files_none", ())),
            )
            for s in stage_data["steps"]
        )
        stages.append(
            StageDefinition(
                stage_id=stage_data["stage_id"],
                name=stage_data["name"],
                order=stage_data["order"],
                steps=steps,
                depends_on=tuple(stage_data.get("depends_on", ())),
                group_id=stage_data.get("group_id", "default"),
            )
        )
    stages_by_id = {stage.stage_id: stage for stage in stages}
    groups = tuple(
        GroupDefinition(
            group_id=group_data["group_id"],
            name=group_data["name"],
            order=group_data["order"],
            depends_on=tuple(group_data.get("depends_on", ())),
            stages=tuple(stages_by_id[item] for item in group_data["stage_ids"]),
        )
        for group_data in data.get("groups", ())
    )
    return ResolvedPipelineDefinition(
        id=EntityId(definition_id),
        config_version_id=EntityId(config_version_id),
        content_hash=data["content_hash"],
        stages=tuple(stages),
        groups=groups,
        schema_version=data["schema_version"],
    )


class SqlResolvedDefinitionRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, definition: ResolvedPipelineDefinition) -> None:
        from datetime import UTC, datetime

        row = ResolvedDefinitionModel(
            id=str(definition.id),
            config_version_id=str(definition.config_version_id),
            resolved_yaml=_resolved_to_json(definition),
            created_at=datetime.now(UTC),
        )
        self._session.add(row)
        self._session.commit()

    def get_by_config_version(
        self, config_version_id: EntityId
    ) -> ResolvedPipelineDefinition | None:
        row = (
            self._session.query(ResolvedDefinitionModel)
            .filter(ResolvedDefinitionModel.config_version_id == str(config_version_id))
            .first()
        )
        if row is None:
            return None
        return _resolved_from_json(row.id, row.config_version_id, row.resolved_yaml)
