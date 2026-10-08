import json
from typing import Any

from app.domain.common.errors import DomainValidationError
from app.domain.pipelines.definitions import (
    ControlledCommand,
    ResolvedPipelineDefinition,
    StageDefinition,
    StepDefinition,
)
from app.domain.pipelines.models import (
    PipelineConfigVersion,
    PipelineDefinitionMode,
)


# Converts STANDARD_TEMPLATE JSON into the immutable topology consumed
# by PipelineRun and the Task 3 execution engine.
class StandardTemplateResolver:
    def resolve(self, config: PipelineConfigVersion) -> ResolvedPipelineDefinition:
        if config.definition_mode is not PipelineDefinitionMode.STANDARD_TEMPLATE:
            raise DomainValidationError(
                "standard template resolver received an unsupported definition mode"
            )
        try:
            configuration = json.loads(config.canonical_definition)
        except (TypeError, json.JSONDecodeError) as exc:
            raise DomainValidationError(
                "pipeline configuration must contain valid JSON"
            ) from exc
        configuration = self._object(configuration, "pipeline configuration")
        stages_data = self._required_list(configuration, "stages", "pipeline")
        if not stages_data:
            raise DomainValidationError("pipeline stages must not be empty")

        # Stage IDs, names, order, and dependencies remain user-defined data.
        # Execution never assigns meaning to names such as build or test.
        stages = tuple(
            self._stage(stage_data, index)
            for index, stage_data in enumerate(stages_data)
        )

        # ResolvedPipelineDefinition reuses the domain DAG validator for
        # duplicate IDs/orders, missing dependencies, self-links, and cycles.
        return ResolvedPipelineDefinition(
            config_version_id=config.id,
            content_hash=config.content_hash,
            schema_version=config.schema_version,
            stages=stages,
        )

    def _stage(self, value: Any, index: int) -> StageDefinition:
        data = self._object(value, f"stages[{index}]")
        stage_id = self._required_text(data, "id", f"stages[{index}]")
        name = self._required_text(data, "name", f"stages[{index}]")
        order = self._required_integer(data, "order", f"stages[{index}]")
        depends_on = self._text_tuple(
            data.get("depends_on", []), f"stages[{index}].depends_on"
        )
        steps_data = self._required_list(data, "steps", f"stages[{index}]")
        if not steps_data:
            raise DomainValidationError(f"stages[{index}].steps must not be empty")

        # Each configured step becomes the existing StepDefinition model;
        # arbitrary step names and IDs have no effect on execution behavior.
        steps = tuple(
            self._step(step_data, index, step_index)
            for step_index, step_data in enumerate(steps_data)
        )
        return StageDefinition(
            stage_id=stage_id,
            name=name,
            order=order,
            depends_on=depends_on,
            steps=steps,
        )

    def _step(self, value: Any, stage_index: int, step_index: int) -> StepDefinition:
        location = f"stages[{stage_index}].steps[{step_index}]"
        data = self._object(value, location)
        operation_data = data.get("operation")
        if operation_data is None:
            raise DomainValidationError(f"{location}.operation is required")
        operation = self._command(operation_data, f"{location}.operation")
        continue_on_error = data.get("continue_on_error", False)
        if not isinstance(continue_on_error, bool):
            raise DomainValidationError(
                f"{location}.continue_on_error must be a boolean"
            )
        return StepDefinition(
            step_id=self._required_text(data, "id", location),
            name=self._required_text(data, "name", location),
            order=self._required_integer(data, "order", location),
            depends_on=self._text_tuple(
                data.get("depends_on", []), f"{location}.depends_on"
            ),
            operation=operation,
            continue_on_error=continue_on_error,
        )

    def _command(self, value: Any, location: str) -> ControlledCommand:
        data = self._object(value, location)
        operation_type = self._required_text(data, "type", location)
        if operation_type != "command":
            raise DomainValidationError(
                f"{location}.type is unsupported: {operation_type}"
            )
        argv = self._required_list(data, "argv", location)
        if not argv:
            raise DomainValidationError("controlled command argv must not be empty")
        arguments = self._text_tuple(argv, f"{location}.argv")
        working_directory = data.get("working_directory")
        if working_directory is not None and not isinstance(working_directory, str):
            raise DomainValidationError(
                f"{location}.working_directory must be a string"
            )
        timeout = data.get("timeout_seconds")
        if timeout is not None and (
            not isinstance(timeout, int) or isinstance(timeout, bool)
        ):
            raise DomainValidationError(
                f"{location}.timeout_seconds must be an integer"
            )

        # Map configuration directly to the existing controlled-command
        # abstraction so the resolver cannot bypass Task 3 safety rules.
        return ControlledCommand(
            argv=arguments,
            working_directory=working_directory,
            timeout_seconds=timeout,
        )

    @staticmethod
    def _object(value: Any, location: str) -> dict[str, Any]:
        if not isinstance(value, dict):
            raise DomainValidationError(f"{location} must be an object")
        return value

    @staticmethod
    def _required_list(data: dict[str, Any], key: str, location: str) -> list[Any]:
        if key not in data:
            raise DomainValidationError(f"{location}.{key} is required")
        value = data[key]
        if not isinstance(value, list):
            raise DomainValidationError(f"{location}.{key} must be a list")
        return value

    @staticmethod
    def _required_text(data: dict[str, Any], key: str, location: str) -> str:
        if key not in data:
            raise DomainValidationError(f"{location}.{key} is required")
        value = data[key]
        if not isinstance(value, str):
            raise DomainValidationError(f"{location}.{key} must be a string")
        return value

    @staticmethod
    def _required_integer(data: dict[str, Any], key: str, location: str) -> int:
        if key not in data:
            raise DomainValidationError(f"{location}.{key} is required")
        value = data[key]
        if not isinstance(value, int) or isinstance(value, bool):
            raise DomainValidationError(f"{location}.{key} must be an integer")
        return value

    @staticmethod
    def _text_tuple(value: Any, location: str) -> tuple[str, ...]:
        if not isinstance(value, list):
            raise DomainValidationError(f"{location} must be a list")
        for item in value:
            if not isinstance(item, str):
                raise DomainValidationError(f"{location} entries must be strings")
        return tuple(value)
