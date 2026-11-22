import hashlib
import json
import re
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID, uuid4
from xml.etree import ElementTree

from app.core.exceptions import (
    ConflictError,
    EntityNotFoundError,
    OperationNotReadyError,
)
from app.domain.releases import Release, ReleaseArtifact, ReleaseArtifactKind
from app.services.release_eligibility import is_release_eligible_run

_IMAGE_REFERENCE = re.compile(r"(?P<name>[^\s@]+)@sha256:(?P<digest>[0-9a-f]{64})")
_MAX_COVERAGE_REPORT_BYTES = 5 * 1024 * 1024


def _coverage_threshold(run) -> float | None:
    resolved_definition = getattr(run, "resolved_definition", None)
    for stage in getattr(resolved_definition, "stages", ()):
        for step in stage.steps:
            if step.step_id not in {"pytest_coverage", "npm_test_coverage"}:
                continue
            for argument in getattr(step.operation, "argv", ()):
                if argument.startswith("--cov-fail-under="):
                    try:
                        value = float(argument.partition("=")[2])
                    except ValueError:
                        return None
                    return value if 0 < value <= 100 else None
            for name, raw_value in getattr(step.operation, "environment", ()):
                if name != "ORVION_COVERAGE_THRESHOLD":
                    continue
                try:
                    value = float(raw_value)
                except ValueError:
                    return None
                return value if 0 < value <= 100 else None
    return None


def _coverage_metadata(name: str, raw: str, threshold: float | None) -> dict:
    metadata: dict[str, object] = {
        "coverage_status": "INVALID",
        "coverage_threshold_status": "NOT_CONFIGURED",
    }
    if len(raw.encode("utf-8")) > _MAX_COVERAGE_REPORT_BYTES:
        metadata["coverage_reason"] = "REPORT_TOO_LARGE"
        return metadata
    try:
        if name == "coverage.xml":
            if "<!DOCTYPE" in raw.upper() or "<!ENTITY" in raw.upper():
                raise ValueError("unsafe XML declaration")
            root = ElementTree.fromstring(raw)
            line_rate = root.attrib.get("line-rate")
            if line_rate is None:
                covered = float(root.attrib["lines-covered"])
                valid = float(root.attrib["lines-valid"])
                percentage = 100 * covered / valid if valid else 0.0
            else:
                percentage = 100 * float(line_rate)
        elif name == "coverage-summary.json":
            document = json.loads(raw)
            percentage = float(document["total"]["lines"]["pct"])
        else:
            return metadata
        if not 0 <= percentage <= 100:
            raise ValueError("coverage percentage is outside 0-100")
    except (
        ElementTree.ParseError,
        KeyError,
        TypeError,
        ValueError,
        json.JSONDecodeError,
    ):
        metadata["coverage_reason"] = "REPORT_INVALID"
        return metadata
    metadata.update(
        {
            "coverage_status": "VALID",
            "coverage_percent": round(percentage, 2),
        }
    )
    if threshold is not None:
        metadata.update(
            {
                "coverage_threshold": threshold,
                "coverage_threshold_status": (
                    "PASSED" if percentage >= threshold else "FAILED"
                ),
            }
        )
    return metadata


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
        coverage_threshold = _coverage_threshold(run)
        for artifact in self._artifacts.list(run.id):
            stage_group = groups.get(artifact.stage_definition_id, "").casefold()
            kind = kind_by_group.get(stage_group)
            if stage_group == "package" and artifact.step_definition_id in {
                "trivy_built_image",
                "bind_sbom",
                "license_compliance",
                "provenance_attestation",
                "cosign_sign_verify",
            }:
                kind = ReleaseArtifactKind.SECURITY_RESULT
            if kind:
                metadata = {
                    "name": artifact.name,
                    "content_type": artifact.content_type,
                    "size_bytes": artifact.size_bytes,
                    "run_id": str(run.id),
                    "pipeline_id": str(run.pipeline_id),
                    "project_id": str(project.id),
                    "commit": run.source_commit,
                    "image_digest": image_reference,
                }
                if artifact.name in {"coverage.xml", "coverage-summary.json"}:
                    try:
                        _, coverage_raw = self._artifacts.read_text(run.id, artifact.id)
                    except (OSError, UnicodeError):
                        coverage_raw = ""
                    metadata.update(
                        _coverage_metadata(
                            artifact.name, coverage_raw, coverage_threshold
                        )
                    )
                if artifact.name in {
                    "architecture-compliance.json",
                    "trivy-iac.json",
                    "sbom-binding.json",
                    "license-compliance.json",
                    "provenance.json",
                    "signing.json",
                }:
                    try:
                        _, raw = self._artifacts.read_text(run.id, artifact.id)
                        document = json.loads(raw)
                    except (OSError, UnicodeError, json.JSONDecodeError):
                        document = {}
                    if isinstance(document, dict):
                        evidence_document = (
                            document.get("orvion", {})
                            if artifact.name == "provenance.json"
                            else document
                        )
                        if not isinstance(evidence_document, dict):
                            evidence_document = {}
                        for key in (
                            "status",
                            "component_id",
                            "sbom_sha256",
                            "format",
                            "reason",
                        ):
                            if evidence_document.get(key) is not None:
                                metadata[key] = str(evidence_document[key])[:2048]
                        for source_key, metadata_key in (
                            ("run_id", "evidence_run_id"),
                            ("commit", "evidence_commit"),
                            ("image_digest", "evidence_image_digest"),
                        ):
                            if evidence_document.get(source_key) is not None:
                                metadata[metadata_key] = str(
                                    evidence_document[source_key]
                                )[:2048]
                        if artifact.name == "provenance.json":
                            subjects = document.get("subject") or []
                            predicate = document.get("predicate") or {}
                            build = predicate.get("buildDefinition") or {}
                            details = predicate.get("runDetails") or {}
                            if subjects and isinstance(subjects[0], dict):
                                digest = subjects[0].get("digest") or {}
                                if isinstance(digest, dict) and digest.get("sha256"):
                                    metadata["provenance_digest"] = str(
                                        digest["sha256"]
                                    )[:64]
                            parameters = build.get("externalParameters") or {}
                            if isinstance(parameters, dict) and parameters.get(
                                "sourceCommit"
                            ):
                                metadata["provenance_commit"] = str(
                                    parameters["sourceCommit"]
                                )[:255]
                            invocation = details.get("metadata") or {}
                            if isinstance(invocation, dict) and invocation.get(
                                "invocationId"
                            ):
                                metadata["provenance_run_id"] = str(
                                    invocation["invocationId"]
                                )[:255]
                evidence.append(
                    ReleaseArtifact(
                        release_id=release_id,
                        kind=kind,
                        reference=f"run-artifact:{artifact.id}",
                        sanitized_metadata=metadata,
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
