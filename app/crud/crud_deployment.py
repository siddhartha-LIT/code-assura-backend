"""PostgreSQL persistence for deployment targets and CD versions."""

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError
from app.domain.deployments import (
    CDConfiguration,
    DeploymentEnvironment,
    DeploymentStrategyKind,
    DeploymentTarget,
)
from app.models.deployment import CDConfigurationModel, DeploymentTargetModel


def _target(row: DeploymentTargetModel) -> DeploymentTarget:
    return DeploymentTarget(
        id=row.id,
        organization_id=row.organization_id,
        project_id=UUID(row.project_id),
        pipeline_id=UUID(row.pipeline_id),
        azure_connection_id=row.azure_connection_id,
        subscription_id=row.subscription_id,
        resource_group=row.resource_group,
        acr_resource_id=row.acr_resource_id,
        container_app_environment_resource_id=row.container_app_environment_resource_id,
        container_app_resource_id=row.container_app_resource_id,
        environment=DeploymentEnvironment(row.environment),
        created_by_user_id=row.created_by_user_id,
        validated_at=row.validated_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _configuration(row: CDConfigurationModel) -> CDConfiguration:
    return CDConfiguration(
        id=row.id,
        organization_id=row.organization_id,
        pipeline_id=UUID(row.pipeline_id),
        deployment_target_id=row.deployment_target_id,
        environment=DeploymentEnvironment(row.environment),
        version=row.version,
        strategy_key=DeploymentStrategyKind(row.strategy_key),
        strategy_version=row.strategy_version,
        release_digest=row.release_digest,
        migration_policy=row.migration_policy,
        health_policy=row.health_policy,
        approval_policy=row.approval_policy,
        created_by_user_id=row.created_by_user_id,
        created_at=row.created_at,
    )


class SqlDeploymentStore:
    def __init__(self, session: Session) -> None:
        self._session = session

    def save_target(self, target: DeploymentTarget) -> None:
        row = self._session.get(DeploymentTargetModel, target.id)
        if row is None:
            row = DeploymentTargetModel(id=target.id, created_at=target.created_at)
            self._session.add(row)
        for name in (
            "organization_id",
            "project_id",
            "pipeline_id",
            "azure_connection_id",
            "subscription_id",
            "resource_group",
            "acr_resource_id",
            "container_app_environment_resource_id",
            "container_app_resource_id",
            "environment",
            "created_by_user_id",
            "validated_at",
            "updated_at",
        ):
            value = getattr(target, name)
            if name in {"project_id", "pipeline_id"}:
                value = str(value)
            setattr(
                row,
                name,
                value.value if isinstance(value, DeploymentEnvironment) else value,
            )
        try:
            self._session.commit()
        except IntegrityError as exc:
            self._session.rollback()
            raise ConflictError(
                "A deployment target already exists for this pipeline environment"
            ) from exc

    def get_target(
        self, target_id: UUID, organization_id: UUID
    ) -> DeploymentTarget | None:
        row = self._session.scalar(
            select(DeploymentTargetModel).where(
                DeploymentTargetModel.id == target_id,
                DeploymentTargetModel.organization_id == organization_id,
            )
        )
        return _target(row) if row else None

    def list_targets(
        self, organization_id: UUID, pipeline_id: UUID
    ) -> tuple[DeploymentTarget, ...]:
        rows = self._session.scalars(
            select(DeploymentTargetModel)
            .where(
                DeploymentTargetModel.organization_id == organization_id,
                DeploymentTargetModel.pipeline_id == str(pipeline_id),
            )
            .order_by(DeploymentTargetModel.environment)
        ).all()
        return tuple(_target(row) for row in rows)

    def add_configuration(self, configuration: CDConfiguration) -> None:
        self._session.add(
            CDConfigurationModel(
                id=configuration.id,
                organization_id=configuration.organization_id,
                pipeline_id=str(configuration.pipeline_id),
                deployment_target_id=configuration.deployment_target_id,
                environment=configuration.environment.value,
                version=configuration.version,
                strategy_key=configuration.strategy_key.value,
                strategy_version=configuration.strategy_version,
                release_digest=configuration.release_digest,
                migration_policy=configuration.migration_policy,
                health_policy=configuration.health_policy,
                approval_policy=configuration.approval_policy,
                created_by_user_id=configuration.created_by_user_id,
                created_at=configuration.created_at,
            )
        )
        try:
            self._session.commit()
        except IntegrityError as exc:
            self._session.rollback()
            raise ConflictError(
                "CD configuration version changed concurrently; retry the request"
            ) from exc

    def next_configuration_version(
        self, organization_id: UUID, pipeline_id: UUID
    ) -> int:
        current = self._session.scalar(
            select(func.max(CDConfigurationModel.version)).where(
                CDConfigurationModel.organization_id == organization_id,
                CDConfigurationModel.pipeline_id == str(pipeline_id),
            )
        )
        return int(current or 0) + 1

    def list_configurations(
        self, organization_id: UUID, pipeline_id: UUID
    ) -> tuple[CDConfiguration, ...]:
        rows = self._session.scalars(
            select(CDConfigurationModel)
            .where(
                CDConfigurationModel.organization_id == organization_id,
                CDConfigurationModel.pipeline_id == str(pipeline_id),
            )
            .order_by(CDConfigurationModel.version.desc())
        ).all()
        return tuple(_configuration(row) for row in rows)
