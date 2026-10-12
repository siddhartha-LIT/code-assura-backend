import re
from dataclasses import dataclass, field
from typing import Any, TypeAlias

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
    inputs: tuple[tuple[str, Any], ...] = ()

    def __post_init__(self) -> None:
        require_text(self.action_name, "built-in action name")
        require_text(self.action_version, "built-in action version")
        require_unique((item[0] for item in self.inputs), "built-in action inputs")

    @property
    def reference(self) -> str:
        return f"{self.action_name}@{self.action_version}"

    def input_values(self) -> dict[str, Any]:
        return dict(self.inputs)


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


@dataclass(frozen=True, slots=True)
class ContainerCommand:
    image: str
    argv: tuple[str, ...]
    working_directory: str | None = None
    timeout_seconds: int | None = None
    mount_docker_socket: bool = False
    shared_cache: str | None = None
    environment: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        require_text(self.image, "container image")
        if any(character.isspace() for character in self.image):
            raise DomainValidationError("container image must not contain whitespace")
        if not self.argv:
            raise DomainValidationError("container command run must not be empty")
        for index, argument in enumerate(self.argv):
            require_text(argument, f"container command run[{index}]")
        executable = self.argv[0].replace("\\", "/").rsplit("/", 1)[-1].lower()
        shell_flags = {"-c", "/c", "-command"}
        if executable in {"sh", "bash", "zsh", "cmd", "powershell", "pwsh"} and any(
            argument.lower() in shell_flags for argument in self.argv[1:]
        ):
            raise DomainValidationError("container command must not invoke a shell")
        eval_flags = {"-c", "-e", "--eval"}
        if executable in {
            "python",
            "python3",
            "node",
            "ruby",
            "perl",
        } and any(argument.lower() in eval_flags for argument in self.argv[1:]):
            raise DomainValidationError(
                "container command must not evaluate source text"
            )
        if self.working_directory is not None:
            require_text(self.working_directory, "container command working_directory")
            path = self.working_directory.replace("\\", "/")
            if path.startswith("/") or ".." in path.split("/"):
                raise DomainValidationError(
                    "container command working_directory must stay within the workspace"
                )
        if self.timeout_seconds is not None and self.timeout_seconds <= 0:
            raise DomainValidationError(
                "container command timeout_seconds must be positive"
            )
        if self.shared_cache not in {None, "trivy-db"}:
            raise DomainValidationError("unsupported shared container cache")
        names: set[str] = set()
        for name, value in self.environment:
            if not re.fullmatch(r"[A-Z][A-Z0-9_]*", name):
                raise DomainValidationError(
                    "container environment names must use uppercase letters, digits, "
                    "and underscores"
                )
            if name in names:
                raise DomainValidationError(
                    f"duplicate container environment variable: {name}"
                )
            require_text(value, f"container environment value for {name}")
            names.add(name)


StepOperation: TypeAlias = BuiltInActionReference | ControlledCommand | ContainerCommand


@dataclass(frozen=True, slots=True)
class StepDefinition:
    step_id: str
    name: str
    order: int
    operation: StepOperation
    depends_on: tuple[str, ...] = ()
    if_files_all: tuple[str, ...] = ()
    if_files_none: tuple[str, ...] = ()
    continue_on_error: bool = False

    def __post_init__(self) -> None:
        require_text(self.step_id, "step definition id")
        require_text(self.name, "step definition name")
        require_non_negative(self.order, "step definition order")
        if not isinstance(self.continue_on_error, bool):
            raise DomainValidationError(
                "step definition continue_on_error must be a boolean"
            )
        if not isinstance(
            self.operation,
            (BuiltInActionReference, ControlledCommand, ContainerCommand),
        ):
            raise DomainValidationError("step operation is not supported")
        for field_name, paths in (
            ("if_files_all", self.if_files_all),
            ("if_files_none", self.if_files_none),
        ):
            for path in paths:
                require_text(path, f"step definition {field_name}")
                normalized = path.replace("\\", "/")
                if normalized.startswith("/") or ".." in normalized.split("/"):
                    raise DomainValidationError(
                        f"step definition {field_name} must stay within the workspace"
                    )


@dataclass(frozen=True, slots=True)
class StageDefinition:
    stage_id: str
    name: str
    order: int
    steps: tuple[StepDefinition, ...]
    depends_on: tuple[str, ...] = ()
    group_id: str = "default"

    def __post_init__(self) -> None:
        require_text(self.stage_id, "stage definition id")
        require_text(self.name, "stage definition name")
        require_text(self.group_id, "stage definition group id")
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
class GroupDefinition:
    group_id: str
    name: str
    order: int
    stages: tuple[StageDefinition, ...]
    depends_on: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        require_text(self.group_id, "group definition id")
        require_text(self.name, "group definition name")
        require_non_negative(self.order, "group definition order")
        if not self.stages:
            raise DomainValidationError(
                "group definition must contain at least one stage"
            )
        require_unique(
            (stage.stage_id for stage in self.stages), "stage definition ids"
        )
        require_unique(
            (stage.order for stage in self.stages), "stage definition orders"
        )
        if any(stage.group_id != self.group_id for stage in self.stages):
            raise DomainValidationError("stage definition belongs to another group")
        validate_dependency_graph(
            {stage.stage_id: stage.depends_on for stage in self.stages},
            f"stages in group {self.group_id}",
        )


@dataclass(frozen=True, slots=True)
class ResolvedPipelineDefinition:
    config_version_id: EntityId
    content_hash: str
    stages: tuple[StageDefinition, ...]
    groups: tuple[GroupDefinition, ...] = ()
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
        if self.groups:
            require_unique((group.group_id for group in self.groups), "group ids")
            require_unique((group.order for group in self.groups), "group orders")
            validate_dependency_graph(
                {group.group_id: group.depends_on for group in self.groups},
                "pipeline groups",
            )
            grouped_stages = tuple(
                stage for group in self.groups for stage in group.stages
            )
            if {stage.stage_id for stage in grouped_stages} != {
                stage.stage_id for stage in self.stages
            }:
                raise DomainValidationError(
                    "pipeline groups must contain exactly the resolved stages"
                )

    def stage(self, stage_id: str) -> StageDefinition:
        for stage in self.stages:
            if stage.stage_id == stage_id:
                return stage
        raise DomainValidationError(f"unknown stage definition: {stage_id}")
