from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid5

from app.core.exceptions import EntityNotFoundError
from app.domain.runs.artifacts import RunArtifact
from app.services.ports import PipelineRunRepositoryPort

_ARTIFACT_NAMESPACE = UUID("8dfdd6fa-3e47-46bf-af1d-b61541695b6f")


@dataclass(frozen=True, slots=True)
class _ReportDefinition:
    step_definition_id: str
    relative_path: str
    content_type: str


_REPORTS = (
    _ReportDefinition("ruff_report", ".sdlc/ruff.json", "application/json"),
    _ReportDefinition("mypy", ".sdlc/mypy.json", "application/json"),
    _ReportDefinition("pytest_coverage", ".sdlc/junit.xml", "application/xml"),
    _ReportDefinition("pytest_coverage", ".sdlc/coverage.xml", "application/xml"),
    _ReportDefinition(
        "npm_test_coverage", "coverage/coverage-summary.json", "application/json"
    ),
    _ReportDefinition("gitleaks", ".sdlc/gitleaks.json", "application/json"),
    _ReportDefinition("semgrep", ".sdlc/semgrep.json", "application/json"),
    _ReportDefinition("bandit", ".sdlc/bandit.json", "application/json"),
    _ReportDefinition("pip_audit", ".sdlc/pip-audit.json", "application/json"),
    _ReportDefinition("npm_audit", ".sdlc/npm-audit.json", "application/json"),
    _ReportDefinition(
        "trivy_repository", ".sdlc/trivy-repository.json", "application/json"
    ),
    _ReportDefinition(
        "trivy_built_image", ".sdlc/trivy-image.json", "application/json"
    ),
    _ReportDefinition(
        "trivy_built_image",
        ".sdlc/trivy-image-sbom.cdx.json",
        "application/vnd.cyclonedx+json",
    ),
    _ReportDefinition(
        "architecture_compliance",
        ".sdlc/architecture-compliance.json",
        "application/json",
    ),
    _ReportDefinition("trivy_iac", ".sdlc/trivy-iac.json", "application/json"),
    _ReportDefinition("bind_sbom", ".sdlc/sbom-binding.json", "application/json"),
    _ReportDefinition(
        "license_compliance", ".sdlc/license-compliance.json", "application/json"
    ),
    _ReportDefinition(
        "provenance_attestation", ".sdlc/provenance.json", "application/json"
    ),
    _ReportDefinition("cosign_sign_verify", ".sdlc/signing.json", "application/json"),
)


class RunArtifactService:
    """Discovers only backend-approved text reports in a run workspace."""

    def __init__(self, runs: PipelineRunRepositoryPort, workspace_root: Path) -> None:
        self._runs = runs
        self._workspace_root = workspace_root

    def list(self, run_id: UUID) -> tuple[RunArtifact, ...]:
        run = self._runs.get(run_id)
        if run is None:
            raise EntityNotFoundError("pipeline run", run_id)
        stage_by_step = {
            step.step_id: stage.stage_id
            for stage in run.resolved_definition.stages
            for step in stage.steps
        }
        artifacts: list[RunArtifact] = []
        for report in _REPORTS:
            stage_id = stage_by_step.get(report.step_definition_id)
            if stage_id is None:
                continue
            path = self._safe_report_path(run_id, report.relative_path)
            if path is None or not path.is_file():
                continue
            stat = path.stat()
            artifacts.append(
                RunArtifact(
                    id=self._artifact_id(run_id, report.relative_path),
                    run_id=run_id,
                    stage_definition_id=stage_id,
                    step_definition_id=report.step_definition_id,
                    name=path.name,
                    relative_path=report.relative_path,
                    content_type=report.content_type,
                    size_bytes=stat.st_size,
                    created_at=datetime.fromtimestamp(stat.st_mtime, UTC),
                )
            )
        return tuple(artifacts)

    def get(self, run_id: UUID, artifact_id: UUID) -> tuple[RunArtifact, Path]:
        artifact = next(
            (item for item in self.list(run_id) if item.id == artifact_id), None
        )
        if artifact is None:
            raise EntityNotFoundError("run artifact", artifact_id)
        path = self._safe_report_path(run_id, artifact.relative_path)
        if path is None or not path.is_file():
            raise EntityNotFoundError("run artifact", artifact_id)
        return artifact, path

    def read_text(self, run_id: UUID, artifact_id: UUID) -> tuple[RunArtifact, str]:
        artifact, path = self.get(run_id, artifact_id)
        return artifact, path.read_text(encoding="utf-8", errors="replace")

    def _safe_report_path(self, run_id: UUID, relative_path: str) -> Path | None:
        workspace = (self._workspace_root.resolve() / str(run_id)).resolve()
        candidate = (workspace / relative_path).resolve()
        try:
            candidate.relative_to(workspace)
        except ValueError:
            return None
        return candidate

    @staticmethod
    def _artifact_id(run_id: UUID, relative_path: str) -> UUID:
        return uuid5(_ARTIFACT_NAMESPACE, f"{run_id}:{relative_path}")
