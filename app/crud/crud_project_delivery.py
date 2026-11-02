from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, ProgrammingError

from app.core.exceptions import ConflictError
from app.domain.project_delivery import (
    ApprovalDecision,
    BundleItem,
    DeliveryEnvironment,
    DeploymentApproval,
    DeploymentStatus,
    ProjectCDConfiguration,
    ProjectDeployment,
    ProjectReleaseBundle,
    QAEvidence,
    RegistryBinding,
)
from app.models.project_delivery import (
    ComponentRegistryBindingModel,
    DeploymentApprovalModel,
    ProjectCDConfigurationModel,
    ProjectDeploymentModel,
    ProjectReleaseBundleModel,
    QAEvidenceModel,
)


def _binding(row):
    return RegistryBinding(
        id=row.id,
        organization_id=row.organization_id,
        project_id=UUID(row.project_id),
        component_id=UUID(row.component_id),
        pipeline_id=UUID(row.pipeline_id),
        azure_connection_id=row.azure_connection_id,
        subscription_id=row.subscription_id,
        resource_group=row.resource_group,
        registry_resource_id=row.registry_resource_id,
        login_server=row.login_server,
        image_repository=row.image_repository,
        publish_mode=row.publish_mode,
        created_by_user_id=row.created_by_user_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _bundle(row):
    return ProjectReleaseBundle(
        id=row.id,
        organization_id=row.organization_id,
        project_id=UUID(row.project_id),
        version=row.version,
        items=tuple(
            BundleItem(
                component_id=UUID(i["component_id"]),
                pipeline_id=UUID(i["pipeline_id"]),
                release_id=UUID(i["release_id"]),
                source_commit=i["source_commit"],
                registry_resource_id=i["registry_resource_id"],
                image_reference=i["image_reference"],
                image_digest=i["image_digest"],
                evidence=tuple(i["evidence"]),
            )
            for i in row.items
        ),
        eligibility=row.eligibility,
        created_by_user_id=row.created_by_user_id,
        created_at=row.created_at,
    )


def _configuration(row):
    return ProjectCDConfiguration(
        id=row.id,
        organization_id=row.organization_id,
        project_id=UUID(row.project_id),
        version=row.version,
        environments=tuple(DeliveryEnvironment(i) for i in row.environments),
        component_ids=tuple(UUID(i) for i in row.component_ids),
        bindings=tuple(row.bindings),
        dependencies=tuple(row.dependencies),
        approval_policy=row.approval_policy,
        created_by_user_id=row.created_by_user_id,
        created_at=row.created_at,
    )


def _deployment(row):
    return ProjectDeployment(
        id=row.id,
        organization_id=row.organization_id,
        project_id=UUID(row.project_id),
        bundle_id=row.bundle_id,
        configuration_id=row.configuration_id,
        environment=DeliveryEnvironment(row.environment),
        status=DeploymentStatus(row.status),
        component_ids=tuple(UUID(i) for i in row.component_ids),
        component_records=tuple(row.component_records),
        migration_records=tuple(row.migration_records),
        blockers=tuple(row.blockers),
        idempotency_key_hash=row.idempotency_key_hash,
        created_by_user_id=row.created_by_user_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _approval(row):
    return DeploymentApproval(
        id=row.id,
        organization_id=row.organization_id,
        project_id=UUID(row.project_id),
        deployment_id=row.deployment_id,
        environment=DeliveryEnvironment(row.environment),
        gate=row.gate,
        decision=ApprovalDecision(row.decision),
        digest_map=row.digest_map,
        decided_by_user_id=row.decided_by_user_id,
        reason=row.reason,
        created_at=row.created_at,
    )


def _qa_evidence(row):
    return QAEvidence(
        id=row.id,
        organization_id=row.organization_id,
        project_id=UUID(row.project_id),
        deployment_id=row.deployment_id,
        provider=row.provider,
        external_run_id=row.external_run_id,
        outcome=row.outcome,
        digest_map=row.digest_map,
        signature_digest=row.signature_digest,
        received_by_user_id=row.received_by_user_id,
        created_at=row.created_at,
    )


class SqlProjectDeliveryStore:
    def __init__(self, session_factory):
        self._session_factory = session_factory

    def save_registry_binding(self, item):
        with self._session_factory() as session:
            row = session.scalar(
                select(ComponentRegistryBindingModel).where(
                    ComponentRegistryBindingModel.organization_id
                    == item.organization_id,
                    ComponentRegistryBindingModel.component_id
                    == str(item.component_id),
                )
            )
            if row is None:
                row = ComponentRegistryBindingModel(
                    id=item.id,
                    organization_id=item.organization_id,
                    project_id=str(item.project_id),
                    component_id=str(item.component_id),
                    pipeline_id=str(item.pipeline_id),
                    created_at=item.created_at,
                )
                session.add(row)
            for name in (
                "azure_connection_id",
                "subscription_id",
                "resource_group",
                "registry_resource_id",
                "login_server",
                "image_repository",
                "publish_mode",
                "created_by_user_id",
                "updated_at",
            ):
                setattr(row, name, getattr(item, name))
            session.commit()
            return item

    def list_registry_bindings(self, organization_id, project_id):
        with self._session_factory() as session:
            try:
                rows = session.scalars(
                    select(ComponentRegistryBindingModel).where(
                        ComponentRegistryBindingModel.organization_id
                        == organization_id,
                        ComponentRegistryBindingModel.project_id == str(project_id),
                    )
                ).all()
            except ProgrammingError:
                session.rollback()
                return ()
            return tuple(_binding(row) for row in rows)

    def _next(self, model, organization_id, project_id):
        with self._session_factory() as session:
            current = session.scalar(
                select(func.max(model.version)).where(
                    model.organization_id == organization_id,
                    model.project_id == str(project_id),
                )
            )
            return int(current or 0) + 1

    def next_bundle_version(self, organization_id, project_id):
        return self._next(ProjectReleaseBundleModel, organization_id, project_id)

    def next_configuration_version(self, organization_id, project_id):
        return self._next(ProjectCDConfigurationModel, organization_id, project_id)

    def add_bundle(self, item):
        with self._session_factory() as session:
            session.add(
                ProjectReleaseBundleModel(
                    id=item.id,
                    organization_id=item.organization_id,
                    project_id=str(item.project_id),
                    version=item.version,
                    items=[
                        {
                            "component_id": str(i.component_id),
                            "pipeline_id": str(i.pipeline_id),
                            "release_id": str(i.release_id),
                            "source_commit": i.source_commit,
                            "registry_resource_id": i.registry_resource_id,
                            "image_reference": i.image_reference,
                            "image_digest": i.image_digest,
                            "evidence": list(i.evidence),
                        }
                        for i in item.items
                    ],
                    eligibility=item.eligibility,
                    created_by_user_id=item.created_by_user_id,
                    created_at=item.created_at,
                )
            )
            try:
                session.commit()
            except IntegrityError as exc:
                session.rollback()
                raise ConflictError(
                    "release bundle version changed concurrently; retry"
                ) from exc
            return item

    def get_bundle(self, organization_id, item_id):
        with self._session_factory() as session:
            row = session.scalar(
                select(ProjectReleaseBundleModel).where(
                    ProjectReleaseBundleModel.organization_id == organization_id,
                    ProjectReleaseBundleModel.id == item_id,
                )
            )
            return _bundle(row) if row else None

    def list_bundles(self, organization_id, project_id):
        with self._session_factory() as session:
            rows = session.scalars(
                select(ProjectReleaseBundleModel)
                .where(
                    ProjectReleaseBundleModel.organization_id == organization_id,
                    ProjectReleaseBundleModel.project_id == str(project_id),
                )
                .order_by(ProjectReleaseBundleModel.version.desc())
            ).all()
            return tuple(_bundle(r) for r in rows)

    def add_configuration(self, item):
        with self._session_factory() as session:
            session.add(
                ProjectCDConfigurationModel(
                    id=item.id,
                    organization_id=item.organization_id,
                    project_id=str(item.project_id),
                    version=item.version,
                    environments=[i.value for i in item.environments],
                    component_ids=[str(i) for i in item.component_ids],
                    bindings=list(item.bindings),
                    dependencies=list(item.dependencies),
                    approval_policy=item.approval_policy,
                    created_by_user_id=item.created_by_user_id,
                    created_at=item.created_at,
                )
            )
            try:
                session.commit()
            except IntegrityError as exc:
                session.rollback()
                raise ConflictError(
                    "CD configuration version changed concurrently; retry"
                ) from exc
            return item

    def get_configuration(self, organization_id, item_id):
        with self._session_factory() as session:
            row = session.scalar(
                select(ProjectCDConfigurationModel).where(
                    ProjectCDConfigurationModel.organization_id == organization_id,
                    ProjectCDConfigurationModel.id == item_id,
                )
            )
            return _configuration(row) if row else None

    def list_configurations(self, organization_id, project_id):
        with self._session_factory() as session:
            rows = session.scalars(
                select(ProjectCDConfigurationModel)
                .where(
                    ProjectCDConfigurationModel.organization_id == organization_id,
                    ProjectCDConfigurationModel.project_id == str(project_id),
                )
                .order_by(ProjectCDConfigurationModel.version.desc())
            ).all()
            return tuple(_configuration(r) for r in rows)

    def add_deployment(self, item):
        with self._session_factory() as session:
            existing = session.scalar(
                select(ProjectDeploymentModel).where(
                    ProjectDeploymentModel.organization_id == item.organization_id,
                    ProjectDeploymentModel.idempotency_key_hash
                    == item.idempotency_key_hash,
                )
            )
            if existing:
                return _deployment(existing)
            session.add(
                ProjectDeploymentModel(
                    id=item.id,
                    organization_id=item.organization_id,
                    project_id=str(item.project_id),
                    bundle_id=item.bundle_id,
                    configuration_id=item.configuration_id,
                    environment=item.environment.value,
                    status=item.status.value,
                    component_ids=[str(i) for i in item.component_ids],
                    component_records=list(item.component_records),
                    migration_records=list(item.migration_records),
                    blockers=list(item.blockers),
                    idempotency_key_hash=item.idempotency_key_hash,
                    created_by_user_id=item.created_by_user_id,
                    created_at=item.created_at,
                    updated_at=item.updated_at,
                )
            )
            session.commit()
            return item

    def list_deployments(self, organization_id, project_id):
        with self._session_factory() as session:
            rows = session.scalars(
                select(ProjectDeploymentModel)
                .where(
                    ProjectDeploymentModel.organization_id == organization_id,
                    ProjectDeploymentModel.project_id == str(project_id),
                )
                .order_by(ProjectDeploymentModel.created_at.desc())
            ).all()
            return tuple(_deployment(r) for r in rows)

    def get_deployment(self, organization_id, item_id):
        with self._session_factory() as session:
            row = session.scalar(
                select(ProjectDeploymentModel).where(
                    ProjectDeploymentModel.organization_id == organization_id,
                    ProjectDeploymentModel.id == item_id,
                )
            )
            return _deployment(row) if row else None

    def update_deployment(self, item):
        with self._session_factory() as session:
            row = session.scalar(
                select(ProjectDeploymentModel).where(
                    ProjectDeploymentModel.organization_id == item.organization_id,
                    ProjectDeploymentModel.id == item.id,
                )
            )
            if row is None:
                return None
            row.status = item.status.value
            row.component_records = list(item.component_records)
            row.migration_records = list(item.migration_records)
            row.blockers = list(item.blockers)
            row.updated_at = item.updated_at
            session.commit()
            return item

    def claim_deployment(self, item):
        with self._session_factory() as session:
            row = session.scalar(
                select(ProjectDeploymentModel)
                .where(
                    ProjectDeploymentModel.organization_id == item.organization_id,
                    ProjectDeploymentModel.id == item.id,
                )
                .with_for_update(skip_locked=True)
            )
            if row is None or row.status not in {
                "PENDING",
                "FAILED",
                "PARTIALLY_DEPLOYED",
            }:
                session.rollback()
                return None
            row.status = "RUNNING"
            row.updated_at = item.updated_at
            session.commit()
            return item

    def add_approval(self, item):
        with self._session_factory() as session:
            session.add(
                DeploymentApprovalModel(
                    id=item.id,
                    organization_id=item.organization_id,
                    project_id=str(item.project_id),
                    deployment_id=item.deployment_id,
                    environment=item.environment.value,
                    gate=item.gate,
                    decision=item.decision.value,
                    digest_map=item.digest_map,
                    decided_by_user_id=item.decided_by_user_id,
                    reason=item.reason,
                    created_at=item.created_at,
                )
            )
            session.commit()
            return item

    def list_approvals(self, organization_id, deployment_id):
        with self._session_factory() as session:
            rows = session.scalars(
                select(DeploymentApprovalModel).where(
                    DeploymentApprovalModel.organization_id == organization_id,
                    DeploymentApprovalModel.deployment_id == deployment_id,
                )
            ).all()
            return tuple(_approval(row) for row in rows)

    def add_qa_evidence(self, item):
        with self._session_factory() as session:
            existing = session.scalar(
                select(QAEvidenceModel).where(
                    QAEvidenceModel.organization_id == item.organization_id,
                    QAEvidenceModel.provider == item.provider,
                    QAEvidenceModel.external_run_id == item.external_run_id,
                )
            )
            if existing:
                return _qa_evidence(existing)
            session.add(
                QAEvidenceModel(
                    id=item.id,
                    organization_id=item.organization_id,
                    project_id=str(item.project_id),
                    deployment_id=item.deployment_id,
                    provider=item.provider,
                    external_run_id=item.external_run_id,
                    outcome=item.outcome,
                    digest_map=item.digest_map,
                    signature_digest=item.signature_digest,
                    received_by_user_id=item.received_by_user_id,
                    created_at=item.created_at,
                )
            )
            session.commit()
            return item

    def list_qa_evidence(self, organization_id, deployment_id):
        with self._session_factory() as session:
            rows = session.scalars(
                select(QAEvidenceModel).where(
                    QAEvidenceModel.organization_id == organization_id,
                    QAEvidenceModel.deployment_id == deployment_id,
                )
            ).all()
            return tuple(_qa_evidence(row) for row in rows)
