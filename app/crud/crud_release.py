from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.exceptions import ConflictError
from app.domain.releases import (
    Release,
    ReleaseArtifact,
    ReleaseArtifactKind,
    ReleaseStatus,
)
from app.models.identity import AuditEventModel, OrganizationMembershipModel
from app.models.release import ReleaseArtifactModel, ReleaseModel


def _release(row: ReleaseModel, artifacts: list[ReleaseArtifactModel]) -> Release:
    return Release(
        id=row.id,
        organization_id=row.organization_id,
        project_id=UUID(row.project_id),
        pipeline_id=UUID(row.pipeline_id),
        run_id=UUID(row.run_id),
        pipeline_config_version_id=UUID(row.pipeline_config_version_id),
        repository_id=row.repository_id,
        source_commit=row.source_commit,
        deployment_target_id=row.deployment_target_id,
        azure_connection_id=row.azure_connection_id,
        registry_resource_id=row.registry_resource_id,
        image_reference=row.image_reference,
        image_digest=row.image_digest,
        status=ReleaseStatus(row.status),
        created_by_user_id=row.created_by_user_id,
        idempotency_key_hash=row.idempotency_key_hash,
        created_at=row.created_at,
        artifacts=tuple(
            ReleaseArtifact(
                id=item.id,
                release_id=item.release_id,
                kind=ReleaseArtifactKind(item.kind),
                reference=item.reference,
                digest_algorithm=item.digest_algorithm,
                digest=item.digest,
                sanitized_metadata=item.sanitized_metadata,
                created_at=item.created_at,
            )
            for item in artifacts
        ),
    )


class SqlReleaseStore:
    def __init__(self, session_factory) -> None:
        self._session_factory = session_factory

    @staticmethod
    def _load(session, row: ReleaseModel | None) -> Release | None:
        if row is None:
            return None
        artifacts = session.scalars(
            select(ReleaseArtifactModel)
            .where(ReleaseArtifactModel.release_id == row.id)
            .order_by(ReleaseArtifactModel.kind, ReleaseArtifactModel.created_at)
        ).all()
        return _release(row, list(artifacts))

    def add(self, release: Release) -> Release:
        with self._session_factory() as session:
            existing = session.scalar(
                select(ReleaseModel).where(
                    ReleaseModel.organization_id == release.organization_id,
                    ReleaseModel.idempotency_key_hash == release.idempotency_key_hash,
                )
            )
            if existing:
                return self._load(session, existing)
            membership = session.scalar(
                select(OrganizationMembershipModel).where(
                    OrganizationMembershipModel.organization_id
                    == release.organization_id,
                    OrganizationMembershipModel.user_id == release.created_by_user_id,
                    OrganizationMembershipModel.status == "active",
                )
            )
            if membership is None:
                raise ConflictError(
                    "active organization membership is required for release audit"
                )
            release_row = ReleaseModel(
                    id=release.id,
                    organization_id=release.organization_id,
                    project_id=str(release.project_id),
                    pipeline_id=str(release.pipeline_id),
                    run_id=str(release.run_id),
                    pipeline_config_version_id=str(release.pipeline_config_version_id),
                    repository_id=release.repository_id,
                    source_commit=release.source_commit,
                    deployment_target_id=release.deployment_target_id,
                    azure_connection_id=release.azure_connection_id,
                    registry_resource_id=release.registry_resource_id,
                    image_reference=release.image_reference,
                    image_digest=release.image_digest,
                    status=release.status.value,
                    created_by_user_id=release.created_by_user_id,
                    idempotency_key_hash=release.idempotency_key_hash,
                    created_at=release.created_at,
                )
            session.add(release_row)
            # No ORM relationship connects these rows, so force the parent
            # insert before artifacts that reference its verified image key.
            session.flush()
            session.add_all(
                ReleaseArtifactModel(
                    id=item.id,
                    release_id=item.release_id,
                    kind=item.kind.value,
                    reference=item.reference,
                    digest_algorithm=item.digest_algorithm,
                    digest=item.digest,
                    sanitized_metadata=item.sanitized_metadata,
                    created_at=item.created_at,
                )
                for item in release.artifacts
            )
            session.add(
                AuditEventModel(
                    organization_id=release.organization_id,
                    actor_type="user",
                    actor_membership_id=membership.id,
                    actor_user_id=release.created_by_user_id,
                    actor_service_principal_id=None,
                    action="release.create",
                    resource_type="release",
                    resource_id=str(release.id),
                    decision="allowed",
                    sanitized_metadata={
                        "run_id": str(release.run_id),
                        "pipeline_id": str(release.pipeline_id),
                    },
                    correlation_id=release.idempotency_key_hash,
                )
            )
            try:
                session.commit()
            except IntegrityError as exc:
                session.rollback()
                duplicate = session.scalar(
                    select(ReleaseModel).where(
                        ReleaseModel.organization_id == release.organization_id,
                        ReleaseModel.run_id == str(release.run_id),
                        ReleaseModel.deployment_target_id
                        == release.deployment_target_id,
                    )
                )
                if duplicate:
                    return self._load(session, duplicate)
                raise ConflictError("release identity already exists") from exc
            return release

    def get(self, release_id: UUID, organization_id: UUID) -> Release | None:
        with self._session_factory() as session:
            row = session.scalar(
                select(ReleaseModel).where(
                    ReleaseModel.id == release_id,
                    ReleaseModel.organization_id == organization_id,
                )
            )
            return self._load(session, row)

    def get_by_idempotency(
        self, organization_id: UUID, key_hash: str
    ) -> Release | None:
        with self._session_factory() as session:
            row = session.scalar(
                select(ReleaseModel).where(
                    ReleaseModel.organization_id == organization_id,
                    ReleaseModel.idempotency_key_hash == key_hash,
                )
            )
            return self._load(session, row)

    def get_by_run_target(
        self, organization_id: UUID, run_id: UUID, target_id: UUID
    ) -> Release | None:
        with self._session_factory() as session:
            row = session.scalar(
                select(ReleaseModel).where(
                    ReleaseModel.organization_id == organization_id,
                    ReleaseModel.run_id == str(run_id),
                    ReleaseModel.deployment_target_id == target_id,
                )
            )
            return self._load(session, row)

    def list(
        self, organization_id: UUID, pipeline_id: UUID, offset: int, limit: int
    ) -> tuple[tuple[Release, ...], int]:
        with self._session_factory() as session:
            condition = (
                ReleaseModel.organization_id == organization_id,
                ReleaseModel.pipeline_id == str(pipeline_id),
            )
            rows = session.scalars(
                select(ReleaseModel)
                .where(*condition)
                .order_by(ReleaseModel.created_at.desc())
                .offset(offset)
                .limit(limit)
            ).all()
            total = len(
                session.scalars(select(ReleaseModel.id).where(*condition)).all()
            )
            return tuple(self._load(session, row) for row in rows), total

    def list_by_run(self, organization_id: UUID, run_id: UUID) -> tuple[Release, ...]:
        with self._session_factory() as session:
            rows = session.scalars(
                select(ReleaseModel)
                .where(
                    ReleaseModel.organization_id == organization_id,
                    ReleaseModel.run_id == str(run_id),
                )
                .order_by(ReleaseModel.created_at.desc())
            ).all()
            return tuple(self._load(session, row) for row in rows)
