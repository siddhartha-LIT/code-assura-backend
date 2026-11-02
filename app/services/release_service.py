import hashlib
import re
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID, uuid4

from app.core.exceptions import (
    ConflictError,
    EntityNotFoundError,
    OperationNotReadyError,
)
from app.domain.releases import Release, ReleaseArtifact, ReleaseArtifactKind
from app.services.release_eligibility import is_release_eligible_run

_IMAGE_REFERENCE = re.compile(r"(?P<name>[^\s@]+)@sha256:(?P<digest>[0-9a-f]{64})")


class ReleaseStorePort(Protocol):
    def add(self, release: Release) -> Release: ...
    def get(self, release_id: UUID, organization_id: UUID) -> Release | None: ...
    def get_by_idempotency(
        self, organization_id: UUID, key_hash: str
    ) -> Release | None: ...
    def get_by_run_target(
        self, organization_id: UUID, run_id: UUID, target_id: UUID
    ) -> Release | None: ...
    def list(
        self, organization_id: UUID, pipeline_id: UUID, offset: int, limit: int
    ) -> tuple[tuple[Release, ...], int]: ...
    def list_by_run(
        self, organization_id: UUID, run_id: UUID
    ) -> tuple[Release, ...]: ...


@dataclass(frozen=True, slots=True)
class ReleaseHandoff:
    release: Release
    cd_configuration_id: UUID
    deployment_target_id: UUID
    azure_connection_id: UUID
    strategy_key: str
    environment: str


class ReleaseService:
    def __init__(
        self,
        store: ReleaseStorePort,
        runs,
        pipelines,
        projects,
        repositories,
        artifacts,
        deployments,
    ) -> None:
        self._store = store
        self._runs = runs
        self._pipelines = pipelines
        self._projects = projects
        self._repositories = repositories
        self._artifacts = artifacts
        self._deployments = deployments

    @staticmethod
    def _key_hash(
        organization_id: UUID, run_id: UUID, target_id: UUID, key: str | None
    ) -> str:
        identity = key.strip() if key and key.strip() else f"{run_id}:{target_id}"
        return hashlib.sha256(f"{organization_id}:{identity}".encode()).hexdigest()

    def create_verified(
        self,
        *,
        organization_id: UUID,
        user_id: UUID,
        run_id: UUID,
        deployment_target_id: UUID,
        idempotency_key: str | None,
    ) -> Release:
        run = self._runs.get(run_id)
        pipeline = self._pipelines.get(run.pipeline_id)
        project = self._projects.get_for_organization(
            pipeline.project_id, organization_id
        )
        target = self._deployments.get_target(
            organization_id, pipeline.id, deployment_target_id
        )
        key_hash = self._key_hash(organization_id, run_id, target.id, idempotency_key)
        existing = self._store.get_by_idempotency(organization_id, key_hash)
        if existing:
            if existing.run_id != run_id or existing.deployment_target_id != target.id:
                raise ConflictError(
                    "idempotency key was used for another release request"
                )
            return existing
        if not is_release_eligible_run(run):
            raise OperationNotReadyError(
                "only a successful CI run or a run without blocking failures can "
                "create a release"
            )
        image_reference = run.output_values().get("image_digest", "")
        match = _IMAGE_REFERENCE.fullmatch(image_reference)
        if match is None:
            raise OperationNotReadyError(
                "CI run has no verified immutable published image digest"
            )
        if run.repository_id is None or run.source_commit is None:
            raise OperationNotReadyError(
                "CI run has no immutable source repository and commit evidence"
            )
        repository = self._repositories.get_repository(run.repository_id)
        if repository.pipeline_id != pipeline.id:
            raise EntityNotFoundError("repository", run.repository_id)
        release_id = uuid4()
        evidence: list[ReleaseArtifact] = [
            ReleaseArtifact(
                release_id=release_id,
                kind=ReleaseArtifactKind.IMAGE,
                reference=image_reference,
                digest_algorithm="sha256",
                digest=match.group("digest"),
                sanitized_metadata={"registry_resource_id": target.acr_resource_id},
            )
        ]
        groups = {
            stage.stage_id: stage.group_id
            for group in run.resolved_definition.groups
            for stage in group.stages
        }
        kind_by_group = {
            "build": ReleaseArtifactKind.BUILD_RESULT,
            "test": ReleaseArtifactKind.TEST_RESULT,
            "security": ReleaseArtifactKind.SECURITY_RESULT,
        }
        for stage in run.stages:
            kind = kind_by_group.get(
                groups.get(stage.stage_definition_id, "").casefold()
            )
            if kind:
                evidence.append(
                    ReleaseArtifact(
                        release_id=release_id,
                        kind=kind,
                        reference=f"run:{run.id}/stage:{stage.id}",
                        sanitized_metadata={
                            "status": stage.status.value,
                            "definition_id": stage.stage_definition_id,
                        },
                    )
                )
        for artifact in self._artifacts.list(run.id):
            stage_group = groups.get(artifact.stage_definition_id, "").casefold()
            kind = kind_by_group.get(stage_group)
            if kind:
                evidence.append(
                    ReleaseArtifact(
                        release_id=release_id,
                        kind=kind,
                        reference=f"run-artifact:{artifact.id}",
                        sanitized_metadata={
                            "name": artifact.name,
                            "content_type": artifact.content_type,
                            "size_bytes": artifact.size_bytes,
                        },
                    )
                )
        release = Release(
            id=release_id,
            organization_id=organization_id,
            project_id=project.id,
            pipeline_id=pipeline.id,
            run_id=run.id,
            pipeline_config_version_id=run.config_version.id,
            repository_id=repository.id,
            source_commit=run.source_commit,
            deployment_target_id=target.id,
            azure_connection_id=target.azure_connection_id,
            registry_resource_id=target.acr_resource_id,
            image_reference=image_reference,
            image_digest=match.group("digest"),
            artifacts=tuple(evidence),
            created_by_user_id=user_id,
            idempotency_key_hash=key_hash,
        )
        return self._store.add(release)

    def get(self, organization_id: UUID, release_id: UUID) -> Release:
        release = self._store.get(release_id, organization_id)
        if release is None:
            raise EntityNotFoundError("release", release_id)
        return release

    def list(self, organization_id: UUID, pipeline_id: UUID, offset: int, limit: int):
        pipeline = self._pipelines.get(pipeline_id)
        self._projects.get_for_organization(pipeline.project_id, organization_id)
        return self._store.list(organization_id, pipeline_id, offset, limit)

    def list_by_run(self, organization_id: UUID, run_id: UUID):
        return self._store.list_by_run(organization_id, run_id)

    def run_for_handoff(self, organization_id: UUID, run_id: UUID):
        run = self._runs.get(run_id)
        pipeline = self._pipelines.get(run.pipeline_id)
        self._projects.get_for_organization(pipeline.project_id, organization_id)
        return run

    def matching_target(self, organization_id: UUID, pipeline_id: UUID, binding):
        """Resolve the release target matching an authoritative project binding."""
        return next(
            (
                target
                for target in self._deployments.list_targets(
                    organization_id, pipeline_id
                )
                if target.azure_connection_id
                == UUID(str(binding["azure_connection_id"]))
                and target.subscription_id.casefold()
                == str(binding["subscription_id"]).casefold()
                and target.resource_group.casefold()
                == str(binding["resource_group"]).casefold()
                and target.acr_resource_id.casefold()
                == str(binding["registry_resource_id"]).casefold()
                and target.container_app_environment_resource_id.casefold()
                == str(binding["managed_environment_resource_id"]).casefold()
                and target.container_app_resource_id.casefold()
                == str(binding["container_app_resource_id"]).casefold()
            ),
            None,
        )

    def ensure_matching_target(
        self,
        organization_id: UUID,
        project_id: UUID,
        pipeline_id: UUID,
        user_id: UUID,
        binding,
    ):
        target = self.matching_target(organization_id, pipeline_id, binding)
        if target is not None:
            return target
        current = next(
            iter(self._deployments.list_targets(organization_id, pipeline_id)), None
        )
        return self._deployments.save_target(
            organization_id=organization_id,
            project_id=project_id,
            pipeline_id=pipeline_id,
            created_by_user_id=user_id,
            target_id=current.id if current else None,
            azure_connection_id=UUID(str(binding["azure_connection_id"])),
            subscription_id=str(binding["subscription_id"]),
            resource_group=str(binding["resource_group"]),
            acr_resource_id=str(binding["registry_resource_id"]),
            container_app_environment_resource_id=str(
                binding["managed_environment_resource_id"]
            ),
            container_app_resource_id=str(binding["container_app_resource_id"]),
        )

    def resolve_handoff(
        self,
        organization_id: UUID,
        release_id: UUID,
        configuration_id: UUID | None = None,
    ) -> ReleaseHandoff:
        release = self.get(organization_id, release_id)
        configurations = self._deployments.list_configurations(
            organization_id, release.pipeline_id
        )
        configuration = next(
            (
                item
                for item in configurations
                if configuration_id is None or item.id == configuration_id
            ),
            None,
        )
        if configuration is None:
            raise OperationNotReadyError(
                "no authorized CD configuration is available for this release"
            )
        if configuration.deployment_target_id != release.deployment_target_id:
            raise OperationNotReadyError(
                "CD configuration targets a different deployment target"
            )
        if configuration.release_digest and configuration.release_digest not in {
            release.image_digest,
            release.image_reference,
            f"sha256:{release.image_digest}",
        }:
            raise ConflictError("CD configuration is pinned to another release digest")
        target = self._deployments.get_target(
            organization_id, release.pipeline_id, configuration.deployment_target_id
        )
        return ReleaseHandoff(
            release,
            configuration.id,
            target.id,
            target.azure_connection_id,
            configuration.strategy_key.value,
            configuration.environment.value,
        )
