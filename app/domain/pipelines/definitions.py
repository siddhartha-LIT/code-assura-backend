from dataclasses import dataclass, field
from typing import TypeAlias

from app.domain.common.errors import DomainValidationError
from app.domain.common.identifiers import EntityId, new_entity_id
from app.domain.common.validation import (
    require_non_negative,
    require_text,
    require_unique,
    validate_dependency_graph,
)


@dataclass(frozen=True, slots=True)
class BuiltInActionReference:
    action_name: str
    action_version: str

    def __post_init__(self) -> None:
        require_text(self.action_name, "built-in action name")
        require_text(self.action_version, "built-in action version")


@dataclass(frozen=True, slots=True)
class ControlledCommand:
    argv: tuple[str, ...]
    working_directory: str | None = None
    timeout_seconds: int | None = None

    def __post_init__(self) -> None:
        if not self.argv:
            raise DomainValidationError("controlled command argv must not be empty")
        for index, argument in enumerate(self.argv):
            require_text(argument, f"controlled command argv[{index}]")
        if self.working_directory is not None:
            require_text(self.working_directory, "controlled command working_directory")
        if self.timeout_seconds is not None and self.timeout_seconds <= 0:
            raise DomainValidationError(
                "controlled command timeout_seconds must be positive"
            )


StepOperation: TypeAlias = BuiltInActionReference | ControlledCommand


@dataclass(frozen=True, slots=True)
class StepDefinition:
    step_id: str
    name: str
    order: int
    operation: StepOperation
    depends_on: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        require_text(self.step_id, "step definition id")
        require_text(self.name, "step definition name")
        require_non_negative(self.order, "step definition order")
        if not isinstance(self.operation, (BuiltInActionReference, ControlledCommand)):
            raise DomainValidationError("step operation is not supported")


@dataclass(frozen=True, slots=True)
class StageDefinition:
    stage_id: str
    name: str
    order: int
    steps: tuple[StepDefinition, ...]
    depends_on: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        require_text(self.stage_id, "stage definition id")
        require_text(self.name, "stage definition name")
        require_non_negative(self.order, "stage definition order")
        if not self.steps:
            raise DomainValidationError(
                "stage definition must contain at least one step"
            )
        require_unique((step.step_id for step in self.steps), "step definition ids")
        require_unique((step.order for step in self.steps), "step definition orders")
        validate_dependency_graph(
            {step.step_id: step.depends_on for step in self.steps},
            f"steps in stage {self.stage_id}",
        )


@dataclass(frozen=True, slots=True)
class ResolvedPipelineDefinition:
    config_version_id: EntityId
    content_hash: str
    stages: tuple[StageDefinition, ...]
    schema_version: str = "1"
    id: EntityId = field(default_factory=new_entity_id)

    def __post_init__(self) -> None:
        require_text(self.content_hash, "resolved definition content_hash")
        require_text(self.schema_version, "resolved definition schema_version")
        if not self.stages:
            raise DomainValidationError(
                "resolved pipeline definition must contain at least one stage"
            )
        require_unique((stage.stage_id for stage in self.stages), "stage ids")
        require_unique((stage.order for stage in self.stages), "stage orders")
        validate_dependency_graph(
            {stage.stage_id: stage.depends_on for stage in self.stages},
            "pipeline stages",
        )

    def stage(self, stage_id: str) -> StageDefinition:
        for stage in self.stages:
            if stage.stage_id == stage_id:
                return stage
        raise DomainValidationError(f"unknown stage definition: {stage_id}")
