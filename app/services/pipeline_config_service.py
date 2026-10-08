import json
from dataclasses import replace
from hashlib import sha256
from typing import Any

from app.core.exceptions import (
    ConflictError,
    EntityNotFoundError,
    UnsupportedOperationError,
)
from app.domain.common.identifiers import EntityId
from app.domain.pipelines.definitions import ResolvedPipelineDefinition
from app.domain.pipelines.models import (
    PipelineConfigVersion,
    PipelineDefinitionMode,
)
from app.services.pipeline_yaml import (
    PIPELINE_YAML_RESOLVER_VERSION,
    PipelineYamlResolver,
)
from app.services.ports import (
    PipelineConfigRepositoryPort,
    PipelineDefinitionResolverPort,
    PipelineRepositoryPort,
    ResolvedDefinitionRepositoryPort,
)


class PipelineConfigService:
    def __init__(
        self,
        configs: PipelineConfigRepositoryPort,
        definitions: ResolvedDefinitionRepositoryPort,
        pipelines: PipelineRepositoryPort,
        resolver: PipelineDefinitionResolverPort,
    ) -> None:
        self._configs = configs
        self._definitions = definitions
        self._pipelines = pipelines
        self._resolver = resolver

    def publish(
        self,
        pipeline_id: EntityId,
        definition_mode: PipelineDefinitionMode,
        configuration: dict[str, Any],
        schema_version: str = "1",
    ) -> PipelineConfigVersion:
        pipeline = self._pipelines.get(pipeline_id)
        if pipeline is None:
            raise EntityNotFoundError("pipeline", pipeline_id)
        if definition_mode is not PipelineDefinitionMode.STANDARD_TEMPLATE:
            raise UnsupportedOperationError("Advanced DevOps YAML is not supported")
        canonical = json.dumps(
            configuration, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
        content_hash = sha256(canonical.encode("utf-8")).hexdigest()
        if self._configs.exists_hash(pipeline_id, content_hash):
            raise ConflictError("an identical pipeline configuration already exists")
        config = PipelineConfigVersion(
            pipeline_id=pipeline_id,
            version=self._configs.next_version(pipeline_id),
            definition_mode=definition_mode,
            canonical_definition=canonical,
            content_hash=content_hash,
            schema_version=schema_version,
        )

        # Resolve before storing or activating the config. Invalid structure
        # therefore cannot become the pipeline's current configuration.
        resolved = self._resolver.resolve(config)

        # Store both immutable records only after full structural and DAG
        # validation succeeds; make the config active as the final operation.
        self._configs.add(config)
        self._definitions.add(resolved)
        self._pipelines.replace(replace(pipeline, current_config_version_id=config.id))
        return config

    def publish_yaml(
        self,
        pipeline_id: EntityId,
        pipeline_yaml: str,
        config_values: dict[str, Any],
        schema_version: str = "1",
    ) -> PipelineConfigVersion:
        pipeline = self._pipelines.get(pipeline_id)
        if pipeline is None:
            raise EntityNotFoundError("pipeline", pipeline_id)
        canonical = pipeline_yaml.replace("\r\n", "\n").strip() + "\n"
        resolution_context = json.dumps(
            {
                "config_values": config_values,
                "resolver_version": PIPELINE_YAML_RESOLVER_VERSION,
                "schema_version": schema_version,
            },
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        content_hash = sha256(
            f"{canonical}\x00{resolution_context}".encode()
        ).hexdigest()
        existing = self._configs.get_by_hash(pipeline_id, content_hash)
        if existing is not None:
            if pipeline.current_config_version_id != existing.id:
                self._pipelines.replace(
                    replace(pipeline, current_config_version_id=existing.id)
                )
            return existing
        config = PipelineConfigVersion(
            pipeline_id=pipeline_id,
            version=self._configs.next_version(pipeline_id),
            definition_mode=PipelineDefinitionMode.ADVANCED_DEVOPS_YAML,
            canonical_definition=canonical,
            content_hash=content_hash,
            schema_version=schema_version,
        )
        resolved = PipelineYamlResolver(config_values).resolve(config)
        self._configs.add(config)
        self._definitions.add(resolved)
        self._pipelines.replace(replace(pipeline, current_config_version_id=config.id))
        return config

    def get(self, config_id: EntityId) -> PipelineConfigVersion:
        config = self._configs.get(config_id)
        if config is None:
            raise EntityNotFoundError("pipeline configuration version", config_id)
        return config

    def list(
        self, pipeline_id: EntityId, offset: int, limit: int
    ) -> tuple[tuple[PipelineConfigVersion, ...], int]:
        if self._pipelines.get(pipeline_id) is None:
            raise EntityNotFoundError("pipeline", pipeline_id)
        return self._configs.list_by_pipeline(pipeline_id, offset, limit)

    def register_resolved_definition(
        self, definition: ResolvedPipelineDefinition
    ) -> ResolvedPipelineDefinition:
        self.get(definition.config_version_id)
        if self._definitions.get_by_config_version(definition.config_version_id):
            raise ConflictError(
                "configuration version already has a resolved definition"
            )
        self._definitions.add(definition)
        return definition

    def get_resolved_definition(
        self, config_version_id: EntityId
    ) -> ResolvedPipelineDefinition:
        self.get(config_version_id)
        # Resolved definitions are backend-derived and read-only to API clients.
        definition = self._definitions.get_by_config_version(config_version_id)
        if definition is None:
            raise EntityNotFoundError(
                "resolved pipeline definition for configuration", config_version_id
            )
        return definition


# Materializes runtime entities from an already resolved immutable definition.
# This service deliberately does not invoke the execution engine.
