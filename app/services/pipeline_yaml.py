import re
from typing import Any

import yaml

from app.domain.common.errors import DomainValidationError
from app.domain.pipelines.definitions import (
    BuiltInActionReference,
    ContainerCommand,
    GroupDefinition,
    ResolvedPipelineDefinition,
    StageDefinition,
    StepDefinition,
)
from app.domain.pipelines.models import PipelineConfigVersion

_VARIABLE = re.compile(r"\$\{config\.([a-z][a-z0-9_]*)\}")
_RUNTIME_VARIABLE = re.compile(
    r"\$\{(?:run\.(?:id|pipeline_id|repository|branch|commit_sha|trigger_type|"
    r"triggered_by|commit_author|commit_message|commit_timestamp|pull_request_number)"
    r"|outputs\.[a-z][a-z0-9_]*)\}"
)
_WORKSPACE_ENV_VARIABLE = re.compile(r"\$\{workspace_env\.[A-Z][A-Z0-9_]*\}")
_SENSITIVE_ENV_NAME = re.compile(
    r"(?:PASSWORD|TOKEN|PAT|API_KEY|SECRET|DATABASE_URL|CONNECTION_STRING)$"
)
_ANY_INTERPOLATION = re.compile(r"\$\{[^}]+\}")

# Bump when resolver semantics can change the persisted resolved definition.
# It is part of publish_yaml's immutable content identity so old definitions
# are never reused after a resolver behavior change.
PIPELINE_YAML_RESOLVER_VERSION = "7"

_SCANNER_DEFAULTS: dict[str, str] = {
    "scanner_exclude_csv": (".sdlc,.venv,venv,.git,node_modules,alembic,docs,scripts"),
    "scanner_exclude_regex": (
        r"(^|/)(\.sdlc|\.venv|venv|\.git|node_modules|alembic|docs|scripts)(/|$)"
    ),
    "trivy_severity": "UNKNOWN,LOW,MEDIUM,HIGH,CRITICAL",
    "component_id": "",
    "approved_technologies": "",
    "license_allow": "",
    "license_deny": "",
    "license_review": "",
    "cosign_certificate_oidc_issuer": "",
    "cosign_certificate_identity": "",
}

_BOOLEAN_DEFAULTS: dict[str, bool] = {
    "iac_scanning_enabled": False,
    "cosign_enabled": False,
}


class PipelineYamlResolver:
    """Parses the strict, shell-free pipeline.yaml contract."""

    def __init__(self, config_values: dict[str, Any]) -> None:
        self._config_values = {
            **_SCANNER_DEFAULTS,
            **_BOOLEAN_DEFAULTS,
            **config_values,
        }

    def resolve(self, config: PipelineConfigVersion) -> ResolvedPipelineDefinition:
        try:
            raw = yaml.safe_load(config.canonical_definition)
        except yaml.YAMLError as exc:
            raise DomainValidationError(f"pipeline.yaml is invalid: {exc}") from exc
        document = self._mapping(raw, "pipeline.yaml")
        self._only_keys(document, {"version", "groups"}, "pipeline.yaml")
        version = document.get("version", config.schema_version)
        if str(version) != "1":
            raise DomainValidationError("pipeline.yaml.version must be 1")
        groups_data = self._list(document, "groups", "pipeline.yaml")
        if not groups_data:
            raise DomainValidationError("pipeline.yaml.groups must not be empty")

        groups_list: list[GroupDefinition] = []
        next_stage_order = 0
        for group_index, item in enumerate(groups_data):
            group = self._group(item, group_index, next_stage_order)
            groups_list.append(group)
            next_stage_order += len(group.stages)
        groups = tuple(groups_list)
        stages = tuple(stage for group in groups for stage in group.stages)
        return ResolvedPipelineDefinition(
            config_version_id=config.id,
            content_hash=config.content_hash,
            schema_version="1",
            groups=groups,
            stages=stages,
        )

    def _group(self, value: Any, index: int, first_stage_order: int) -> GroupDefinition:
        location = f"groups[{index}]"
        data = self._mapping(value, location)
        self._only_keys(
            data, {"name", "display_name", "depends_on", "stages"}, location
        )
        group_id = self._identifier(data, "name", location)
        stages_data = self._list(data, "stages", location)
        if not stages_data:
            raise DomainValidationError(f"{location}.stages must not be empty")
        stages = tuple(
            self._stage(
                item,
                index,
                stage_index,
                first_stage_order + stage_index,
                group_id,
            )
            for stage_index, item in enumerate(stages_data)
        )
        return GroupDefinition(
            group_id=group_id,
            name=self._display_name(data, location),
            order=index,
            depends_on=self._identifiers(
                data.get("depends_on", []), f"{location}.depends_on"
            ),
            stages=stages,
        )

    def _stage(
        self,
        value: Any,
        group_index: int,
        stage_index: int,
        stage_order: int,
        group_id: str,
    ) -> StageDefinition:
        location = f"groups[{group_index}].stages[{stage_index}]"
        data = self._mapping(value, location)
        self._only_keys(data, {"name", "display_name", "depends_on", "steps"}, location)
        stage_id = self._identifier(data, "name", location)
        steps_data = self._list(data, "steps", location)
        if not steps_data:
            raise DomainValidationError(f"{location}.steps must not be empty")
        steps = tuple(
            self._step(item, group_index, stage_index, step_index)
            for step_index, item in enumerate(steps_data)
        )
        return StageDefinition(
            stage_id=stage_id,
            name=self._display_name(data, location),
            order=stage_order,
            group_id=group_id,
            depends_on=self._identifiers(
                data.get("depends_on", []), f"{location}.depends_on"
            ),
            steps=steps,
        )

    def _step(
        self, value: Any, group_index: int, stage_index: int, step_index: int
    ) -> StepDefinition:
        location = f"groups[{group_index}].stages[{stage_index}].steps[{step_index}]"
        data = self._mapping(value, location)
        self._only_keys(
            data,
            {
                "name",
                "display_name",
                "depends_on",
                "image",
                "run",
                "uses",
                "with",
                "working_directory",
                "timeout_seconds",
                "mount_docker_socket",
                "shared_cache",
                "environment",
                "continue_on_error",
                "if_files_all",
                "if_files_none",
            },
            location,
        )
        has_container = "image" in data or "run" in data
        has_action = "uses" in data or "with" in data
        if has_container == has_action:
            raise DomainValidationError(
                f"{location} must define exactly one of image + run or uses + with"
            )

        if has_container:
            if "image" not in data or "run" not in data:
                raise DomainValidationError(f"{location} requires both image and run")
            run = self._list(data, "run", location)
            operation = ContainerCommand(
                image=self._interpolate_text(data["image"], f"{location}.image"),
                argv=tuple(
                    self._interpolate_text(item, f"{location}.run[{index}]")
                    for index, item in enumerate(run)
                ),
                working_directory=(
                    self._interpolate_text(
                        data["working_directory"], f"{location}.working_directory"
                    )
                    if data.get("working_directory") is not None
                    else None
                ),
                timeout_seconds=self._timeout(data.get("timeout_seconds"), location),
                mount_docker_socket=self._boolean(
                    data.get("mount_docker_socket", False),
                    f"{location}.mount_docker_socket",
                ),
                shared_cache=self._optional_text(
                    data.get("shared_cache"), f"{location}.shared_cache"
                ),
                environment=self._environment(data.get("environment", {}), location),
            )
        else:
            reference = self._text(data.get("uses"), f"{location}.uses")
            if reference.count("@") != 1:
                raise DomainValidationError(
                    f"{location}.uses must be an action reference such as "
                    "source.checkout@1"
                )
            action_name, action_version = reference.rsplit("@", 1)
            inputs = self._mapping(data.get("with", {}), f"{location}.with")
            operation = BuiltInActionReference(
                action_name=action_name,
                action_version=action_version,
                inputs=tuple(
                    (key, self._interpolate(value, f"{location}.with.{key}"))
                    for key, value in sorted(inputs.items())
                ),
            )

        step_id = self._identifier(data, "name", location)
        return StepDefinition(
            step_id=step_id,
            name=self._display_name(data, location),
            order=step_index,
            depends_on=self._identifiers(
                data.get("depends_on", []), f"{location}.depends_on"
            ),
            operation=operation,
            continue_on_error=self._boolean(
                data.get("continue_on_error", False),
                f"{location}.continue_on_error",
            ),
            if_files_all=self._paths(
                data.get("if_files_all", []), f"{location}.if_files_all"
            ),
            if_files_none=self._paths(
                data.get("if_files_none", []), f"{location}.if_files_none"
            ),
        )

    def _interpolate(self, value: Any, location: str) -> Any:
        if not isinstance(value, str):
            if value is None or isinstance(value, (bool, int, float)):
                return value
            raise DomainValidationError(f"{location} must be a scalar value")
        match = _VARIABLE.fullmatch(value)
        if match:
            return self._config_value(match.group(1), location)
        return self._interpolate_text(value, location)

    def _interpolate_text(self, value: Any, location: str) -> str:
        text = self._text(value, location)

        def replace(match: re.Match[str]) -> str:
            resolved = self._config_value(match.group(1), location)
            if not isinstance(resolved, (str, int, float, bool)):
                raise DomainValidationError(
                    f"{location} references a non-scalar configuration value"
                )
            return (
                str(resolved).lower() if isinstance(resolved, bool) else str(resolved)
            )

        resolved = _VARIABLE.sub(replace, text)
        unresolved = _RUNTIME_VARIABLE.sub("", resolved)
        unresolved = _WORKSPACE_ENV_VARIABLE.sub("", unresolved)
        if _ANY_INTERPOLATION.search(unresolved):
            raise DomainValidationError(
                f"{location} contains an unsupported interpolation expression"
            )
        return resolved

    def _paths(self, value: Any, location: str) -> tuple[str, ...]:
        if not isinstance(value, list):
            raise DomainValidationError(f"{location} must be an array")
        return tuple(
            self._text(item, f"{location}[{index}]") for index, item in enumerate(value)
        )

    def _environment(self, value: Any, location: str) -> tuple[tuple[str, str], ...]:
        entries = self._mapping(value, f"{location}.environment")
        result: list[tuple[str, str]] = []
        for name, raw_value in sorted(entries.items()):
            item_location = f"{location}.environment.{name}"
            resolved = self._interpolate_text(raw_value, item_location)
            reference = _WORKSPACE_ENV_VARIABLE.fullmatch(resolved)
            if _WORKSPACE_ENV_VARIABLE.search(resolved) and reference is None:
                raise DomainValidationError(
                    f"{item_location} must be one complete workspace_env reference"
                )
            if _SENSITIVE_ENV_NAME.search(name) and reference is None:
                raise DomainValidationError(
                    f"{item_location} must use a workspace_env reference"
                )
            result.append((name, resolved))
        return tuple(result)

    @staticmethod
    def _boolean(value: Any, location: str) -> bool:
        if not isinstance(value, bool):
            raise DomainValidationError(f"{location} must be a boolean")
        return value

    def _config_value(self, key: str, location: str) -> Any:
        optional_snapshot_values = {
            "registry_azure_connection_id",
            "registry_subscription_id",
            "registry_resource_id",
            "registry_login_server",
            "registry_image_repository",
        }
        if key in optional_snapshot_values and key not in self._config_values:
            return ""
        if key not in self._config_values:
            raise DomainValidationError(
                f"{location} references unknown configuration value config.{key}"
            )
        return self._config_values[key]

    @staticmethod
    def _only_keys(data: dict[str, Any], allowed: set[str], location: str) -> None:
        unknown = sorted(set(data) - allowed)
        if unknown:
            raise DomainValidationError(
                f"{location} contains unsupported field(s): {', '.join(unknown)}"
            )

    @staticmethod
    def _mapping(value: Any, location: str) -> dict[str, Any]:
        if not isinstance(value, dict) or not all(
            isinstance(key, str) for key in value
        ):
            raise DomainValidationError(f"{location} must be an object")
        return value

    @staticmethod
    def _list(data: dict[str, Any], key: str, location: str) -> list[Any]:
        value = data.get(key)
        if not isinstance(value, list):
            raise DomainValidationError(f"{location}.{key} must be an array")
        return value

    @staticmethod
    def _text(value: Any, location: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise DomainValidationError(f"{location} must be a non-empty string")
        return value.strip()

    def _identifier(self, data: dict[str, Any], key: str, location: str) -> str:
        value = self._text(data.get(key), f"{location}.{key}")
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,62}", value):
            raise DomainValidationError(
                f"{location}.{key} must be a lowercase machine identifier"
            )
        return value

    def _display_name(self, data: dict[str, Any], location: str) -> str:
        return self._text(data.get("display_name"), f"{location}.display_name")

    def _identifiers(self, value: Any, location: str) -> tuple[str, ...]:
        if not isinstance(value, list):
            raise DomainValidationError(f"{location} must be an array")
        return tuple(
            self._identifier({"value": item}, "value", f"{location}[{index}]")
            for index, item in enumerate(value)
        )

    @staticmethod
    def _optional_text(value: Any, location: str) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str) or not value.strip():
            raise DomainValidationError(f"{location} must be a non-empty string")
        return value.strip()

    @staticmethod
    def _timeout(value: Any, location: str) -> int | None:
        if value is None:
            return None
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            raise DomainValidationError(f"{location}.timeout_seconds must be positive")
        return value
