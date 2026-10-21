from uuid import UUID

from app.core.exceptions import ConflictError
from app.domain.deployments import CDConfiguration, DeploymentTarget


class InMemoryDeploymentStore:
    def __init__(self) -> None:
        self.targets: dict[UUID, DeploymentTarget] = {}
        self.configurations: list[CDConfiguration] = []

    def save_target(self, target: DeploymentTarget) -> None:
        for current in self.targets.values():
            if current.id != target.id and (
                current.organization_id,
                current.pipeline_id,
                current.environment,
            ) == (target.organization_id, target.pipeline_id, target.environment):
                raise ConflictError(
                    "A deployment target already exists for this pipeline environment"
                )
        self.targets[target.id] = target

    def get_target(
        self, target_id: UUID, organization_id: UUID
    ) -> DeploymentTarget | None:
        target = self.targets.get(target_id)
        return target if target and target.organization_id == organization_id else None

    def list_targets(
        self, organization_id: UUID, pipeline_id: UUID
    ) -> tuple[DeploymentTarget, ...]:
        return tuple(
            item
            for item in self.targets.values()
            if item.organization_id == organization_id
            and item.pipeline_id == pipeline_id
        )

    def add_configuration(self, configuration: CDConfiguration) -> None:
        if any(
            item.pipeline_id == configuration.pipeline_id
            and item.version == configuration.version
            for item in self.configurations
        ):
            raise ConflictError(
                "CD configuration version changed concurrently; retry the request"
            )
        self.configurations.append(configuration)

    def next_configuration_version(
        self, organization_id: UUID, pipeline_id: UUID
    ) -> int:
        return (
            max(
                (
                    item.version
                    for item in self.configurations
                    if item.organization_id == organization_id
                    and item.pipeline_id == pipeline_id
                ),
                default=0,
            )
            + 1
        )

    def list_configurations(
        self, organization_id: UUID, pipeline_id: UUID
    ) -> tuple[CDConfiguration, ...]:
        return tuple(
            sorted(
                (
                    item
                    for item in self.configurations
                    if item.organization_id == organization_id
                    and item.pipeline_id == pipeline_id
                ),
                key=lambda item: item.version,
                reverse=True,
            )
        )
