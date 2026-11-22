import json
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID

from app.core.exceptions import EntityNotFoundError
from app.domain.common.identifiers import EntityId
from app.domain.runs.models import PipelineRun
from app.domain.runs.status import TERMINAL_STATUSES
from app.domain.security import NormalizedSecurityFinding
from app.services.execution.results import CommandExecutionResult

_REPORTS = {
    "gitleaks": ("Gitleaks", ".sdlc/gitleaks.json"),
    "semgrep": ("Semgrep", ".sdlc/semgrep.json"),
    "bandit": ("Bandit", ".sdlc/bandit.json"),
    "pip_audit": ("pip-audit", ".sdlc/pip-audit.json"),
    "npm_audit": ("npm-audit", ".sdlc/npm-audit.json"),
    "trivy_repository": ("Trivy", ".sdlc/trivy-repository.json"),
    "trivy_built_image": ("Trivy", ".sdlc/trivy-image.json"),
    "trivy_iac": ("Trivy-IaC", ".sdlc/trivy-iac.json"),
    "license_compliance": ("License", ".sdlc/license-compliance.json"),
    "architecture_compliance": (
        "Architecture",
        ".sdlc/architecture-compliance.json",
    ),
}

_FRAMEWORK_CONTROLS = {
    "Gitleaks": {
        "SOC 2": ("CC6.1",),
        "ISO 27001": ("A.8.24",),
        "NIST SSDF": ("PW.4",),
    },
    "Semgrep": {
        "SOC 2": ("CC7.1",),
        "ISO 27001": ("A.8.28",),
        "NIST SSDF": ("PW.7",),
    },
    "Bandit": {
        "SOC 2": ("CC7.1",),
        "ISO 27001": ("A.8.28",),
        "NIST SSDF": ("PW.7",),
    },
    "pip-audit": {
        "SOC 2": ("CC7.1",),
        "ISO 27001": ("A.8.8",),
        "NIST SSDF": ("RV.1",),
    },
    "npm-audit": {
        "SOC 2": ("CC7.1",),
        "ISO 27001": ("A.8.8",),
        "NIST SSDF": ("RV.1",),
    },
    "Trivy": {
        "SOC 2": ("CC7.1",),
        "ISO 27001": ("A.8.8",),
        "NIST SSDF": ("RV.1",),
    },
}


def framework_controls(scanner: str) -> dict[str, list[str]]:
    return {
        framework: list(controls)
        for framework, controls in _FRAMEWORK_CONTROLS.get(scanner, {}).items()
    }


def compliance_coverage(scanners: set[str]) -> list[dict[str, Any]]:
    frameworks = sorted(
        {
            framework
            for mappings in _FRAMEWORK_CONTROLS.values()
            for framework in mappings
        }
    )
    result = []
    for framework in frameworks:
        applicable = {
            control
            for mappings in _FRAMEWORK_CONTROLS.values()
            for control in mappings.get(framework, ())
        }
        evidenced = {
            control
            for scanner in scanners
            for control in _FRAMEWORK_CONTROLS.get(scanner, {}).get(framework, ())
        }
        result.append(
            {
                "framework": framework,
                "evidenced_controls": len(evidenced),
                "applicable_controls": len(applicable),
                "coverage_percent": round(100 * len(evidenced) / len(applicable))
                if applicable
                else 0,
                "controls": sorted(evidenced),
                "statement": (
                    "Evidence coverage only; not certification or attestation."
                ),
            }
        )
    return result


class SecurityFindingStore(Protocol):
    def ingest(
        self,
        run_id,
        pipeline_id,
        scanner,
        step_definition_id,
        status,
        executed_at,
        duration_seconds,
        findings,
        policy_version=1,
        policy_definition=None,
    ) -> None: ...
    def list_findings(self, pipeline_ids): ...
    def list_findings_for_runs(self, run_ids): ...
    def list_scans(self, pipeline_ids): ...
    def list_gate_outcomes(self, pipeline_ids): ...
    def list_audit_events(self, pipeline_ids): ...
    def transition(self, finding_id, pipeline_ids, action, actor, **kwargs): ...
    def purge_scan_evidence(self, cutoff): ...


def _text(value: Any, default: str = "") -> str:
    return str(value).strip() if value not in (None, "") else default


def _severity(value: Any) -> str:
    normalized = _text(value, "UNKNOWN").upper()
    return {"ERROR": "HIGH", "WARNING": "MEDIUM", "INFO": "LOW"}.get(
        normalized,
        normalized
        if normalized in {"CRITICAL", "HIGH", "MEDIUM", "LOW"}
        else "UNKNOWN",
    )


def _bounded(value: str | None, limit: int) -> str | None:
    return value[:limit] if value is not None else None


def _candidate(
    scanner: str,
    rule: str,
    title: str,
    severity: str,
    location: str,
    vulnerability_id: str | None = None,
    description: str = "",
) -> NormalizedSecurityFinding:
    identity = "\x00".join((scanner, rule, location, vulnerability_id or ""))
    fingerprint = sha256(identity.encode("utf-8", errors="replace")).hexdigest()
    action = (
        "Review the scanner evidence, upgrade or remediate the affected code or "
        "dependency, then rerun the pipeline."
    )
    return NormalizedSecurityFinding(
        fingerprint=fingerprint,
        scanner=scanner,
        rule=_bounded(rule or "unknown-rule", 512),
        title=_bounded(title or rule or "Security finding", 1024),
        severity=_severity(severity),
        source_location=_bounded(location or "Not supplied", 2048),
        vulnerability_id=_bounded(vulnerability_id, 255),
        description=description or title or rule,
        recommended_action=action,
    )


def normalize_security_report(
    step_id: str, report: Any
) -> tuple[NormalizedSecurityFinding, ...]:
    scanner = _REPORTS[step_id][0]
    items: list[NormalizedSecurityFinding] = []
    if step_id == "gitleaks" and isinstance(report, list):
        for row in report:
            if not isinstance(row, dict):
                continue
            path = _text(row.get("File"), "Not supplied")
            line = _text(row.get("StartLine"))
            location = f"{path}:{line}" if line else path
            rule = _text(row.get("RuleID"), "secret-detection")
            items.append(
                _candidate(
                    scanner,
                    rule,
                    "Potential secret detected",
                    "CRITICAL",
                    location,
                    description=(
                        "A credential pattern was detected; matched secret material "
                        "is never persisted."
                    ),
                )
            )
    elif step_id == "semgrep" and isinstance(report, dict):
        for row in report.get("results", []):
            if not isinstance(row, dict):
                continue
            extra = row.get("extra") if isinstance(row.get("extra"), dict) else {}
            start = row.get("start") if isinstance(row.get("start"), dict) else {}
            path, line = (
                _text(row.get("path"), "Not supplied"),
                _text(start.get("line")),
            )
            rule = _text(row.get("check_id"), "semgrep-rule")
            items.append(
                _candidate(
                    scanner,
                    rule,
                    _text(extra.get("message"), rule),
                    extra.get("severity"),
                    f"{path}:{line}" if line else path,
                    description=_text(extra.get("message"), rule),
                )
            )
    elif step_id == "bandit" and isinstance(report, dict):
        for row in report.get("results", []):
            if not isinstance(row, dict):
                continue
            path, line = (
                _text(row.get("filename"), "Not supplied"),
                _text(row.get("line_number")),
            )
            rule = _text(row.get("test_id"), "bandit-rule")
            title = _text(row.get("issue_text"), _text(row.get("test_name"), rule))
            items.append(
                _candidate(
                    scanner,
                    rule,
                    title,
                    row.get("issue_severity"),
                    f"{path}:{line}" if line else path,
                    description=title,
                )
            )
    elif step_id in {"pip_audit", "npm_audit"}:
        dependencies = (
            report.get("dependencies", []) if isinstance(report, dict) else report
        )
        if step_id == "npm_audit" and isinstance(report, dict):
            dependencies = report.get("vulnerabilities", {})
            dependencies = (
                [
                    dict(value, name=name)
                    for name, value in dependencies.items()
                    if isinstance(value, dict)
                ]
                if isinstance(dependencies, dict)
                else []
            )
        for dependency in dependencies if isinstance(dependencies, list) else []:
            if not isinstance(dependency, dict):
                continue
            vulns = dependency.get("vulns", dependency.get("vulnerabilities", []))
            if step_id == "npm_audit":
                vulns = dependency.get("via", [])
            for vuln in vulns if isinstance(vulns, list) else []:
                if isinstance(vuln, str):
                    vuln = {"id": vuln, "description": vuln}
                if not isinstance(vuln, dict):
                    continue
                name = _text(dependency.get("name"), "dependency")
                vid = _text(vuln.get("id", vuln.get("url"))) or None
                title = _text(
                    vuln.get("description", vuln.get("title")),
                    f"Vulnerable dependency: {name}",
                )
                items.append(
                    _candidate(
                        scanner,
                        vid or "dependency-advisory",
                        title,
                        vuln.get("severity", dependency.get("severity")),
                        name,
                        vulnerability_id=vid,
                        description=title,
                    )
                )
    elif step_id.startswith("trivy_") and isinstance(report, dict):
        for target in report.get("Results", []):
            if not isinstance(target, dict):
                continue
            location = _text(target.get("Target"), "container image")
            for vuln in target.get("Vulnerabilities") or []:
                if not isinstance(vuln, dict):
                    continue
                vid = _text(vuln.get("VulnerabilityID")) or None
                title = _text(vuln.get("Title"), vid or "Package vulnerability")
                package = _text(vuln.get("PkgName"))
                items.append(
                    _candidate(
                        scanner,
                        vid or "package-vulnerability",
                        title,
                        vuln.get("Severity"),
                        f"{location}:{package}" if package else location,
                        vulnerability_id=vid,
                        description=_text(vuln.get("Description"), title),
                    )
                )
            for finding in target.get("Misconfigurations") or []:
                if not isinstance(finding, dict):
                    continue
                rule = _text(finding.get("ID"), "iac-misconfiguration")
                title = _text(finding.get("Title"), rule)
                items.append(
                    _candidate(
                        scanner,
                        rule,
                        title,
                        finding.get("Severity"),
                        location,
                        description=_text(finding.get("Description"), title),
                    )
                )
    elif step_id == "license_compliance" and isinstance(report, dict):
        for dependency in report.get("dependencies", []):
            if not isinstance(dependency, dict):
                continue
            decision = _text(dependency.get("decision")).upper()
            if decision not in {"DENY", "REVIEW", "UNKNOWN"}:
                continue
            name = _text(dependency.get("name"), "dependency")
            licenses = (
                ", ".join(str(item) for item in dependency.get("licenses", []) if item)
                or "unknown"
            )
            items.append(
                _candidate(
                    scanner,
                    f"license-{decision.casefold()}",
                    f"{decision.title()} license decision for {name}",
                    "HIGH" if decision == "DENY" else "MEDIUM",
                    _text(dependency.get("purl"), name),
                    description=f"Normalized licenses: {licenses}",
                )
            )
    elif step_id == "architecture_compliance" and isinstance(report, dict):
        status = _text(report.get("status")).upper()
        if status in {"FAIL", "REVIEW"}:
            technology = _text(report.get("technology"), "unknown")
            items.append(
                _candidate(
                    scanner,
                    "approved-technology",
                    "Technology requires architecture review",
                    "HIGH" if status == "FAIL" else "MEDIUM",
                    technology,
                    description=(
                        "Technology is not confirmed by the configured allowlist."
                    ),
                )
            )
    # Several scanners can repeat the same advisory through multiple dependency
    # paths. Persist one occurrence per stable finding fingerprint for this step.
    return tuple({item.fingerprint: item for item in items}.values())


class SecurityIngestionService:
    def __init__(self, store: SecurityFindingStore, retention_days: int = 90) -> None:
        self._store = store
        self._retention_days = retention_days

    def ingest_step(
        self,
        run: PipelineRun,
        step_id: str,
        workspace: Path,
        result: CommandExecutionResult,
    ) -> None:
        report_definition = _REPORTS.get(step_id)
        if report_definition is None or result.skipped:
            return
        self._store.purge_scan_evidence(
            datetime.now(UTC) - timedelta(days=self._retention_days)
        )
        try:
            report = json.loads(
                (workspace / report_definition[1]).read_text(encoding="utf-8")
            )
        except (OSError, UnicodeError, json.JSONDecodeError):
            return
        findings = normalize_security_report(step_id, report)
        executed_at = result.finished_at or datetime.now(UTC)
        started_at = result.started_at or executed_at
        self._store.ingest(
            run.id,
            run.pipeline_id,
            report_definition[0],
            step_id,
            "PASSED" if result.succeeded else "FAILED",
            executed_at,
            max(0, int((executed_at - started_at).total_seconds())),
            findings,
            run.config_version.version,
            {
                "config_version_id": str(run.config_version.id),
                "content_hash": run.config_version.content_hash,
                "schema_version": run.config_version.schema_version,
            },
        )

    def backfill_workspaces(self, runs, workspace_root: Path) -> dict[str, int]:
        """Import genuine retained scanner reports from completed run workspaces.

        This is deliberately idempotent: the store keys scans and occurrences by
        their original run/step identities. Workspaces without a matching run and
        reports without recorded step timestamps are ignored rather than guessed.
        """
        imported = skipped = invalid = 0
        if not workspace_root.is_dir():
            return {"imported": 0, "skipped": 0, "invalid": 0}
        for workspace in workspace_root.iterdir():
            if not workspace.is_dir():
                continue
            try:
                run_id = UUID(workspace.name)
                run = runs.get(run_id)
            except (ValueError, TypeError, EntityNotFoundError, KeyError):
                skipped += 1
                continue
            if run is None:
                skipped += 1
                continue
            steps = {
                step.step_definition_id: step
                for stage in run.stages
                for step in stage.steps
            }
            for step_id, (_, relative_path) in _REPORTS.items():
                report_path = workspace / relative_path
                if not report_path.is_file():
                    continue
                step = steps.get(step_id)
                if step is None or step.started_at is None or step.finished_at is None:
                    skipped += 1
                    continue
                try:
                    json.loads(report_path.read_text(encoding="utf-8"))
                except (OSError, UnicodeError, json.JSONDecodeError):
                    invalid += 1
                    continue
                self.ingest_step(
                    run,
                    step_id,
                    workspace,
                    CommandExecutionResult(
                        stdout="",
                        stderr="",
                        exit_code=(
                            0 if step.status.value == "PASSED" else step.exit_code or 1
                        ),
                        started_at=step.started_at,
                        finished_at=step.finished_at,
                    ),
                )
                imported += 1
        return {"imported": imported, "skipped": skipped, "invalid": invalid}


class SecurityQueryService:
    def __init__(
        self, store: SecurityFindingStore, projects, pipelines, runs=None
    ) -> None:
        self._store, self._projects, self._pipelines = store, projects, pipelines
        self._runs = runs

    def snapshot(
        self,
        organization_id: UUID,
        project_id: UUID | None = None,
        offset: int = 0,
        limit: int = 50,
    ) -> dict[str, Any]:
        projects, _ = self._projects.list_for_organization(organization_id, 0, 1000)
        if project_id is not None:
            projects = tuple(item for item in projects if item.id == project_id)
        pipeline_projects: dict[EntityId, str] = {}
        pipeline_project_ids: dict[EntityId, EntityId] = {}
        for project in projects:
            pipelines, _ = self._pipelines.list_by_project(project.id, 0, 1000)
            pipeline_projects.update({item.id: project.name for item in pipelines})
            pipeline_project_ids.update({item.id: project.id for item in pipelines})
        pipeline_ids = tuple(pipeline_projects)
        all_findings = self._store.list_findings(pipeline_ids)
        all_scans = self._store.list_scans(pipeline_ids)
        findings = all_findings[offset : offset + limit]
        scans = all_scans[offset : offset + limit]
        all_gates = self._store.list_gate_outcomes(pipeline_ids)
        all_audit = self._store.list_audit_events(pipeline_ids)
        active_runs = 0
        if self._runs is not None:
            for pipeline_id in pipeline_ids:
                recent, _ = self._runs.list(pipeline_id, 0, 25)
                active_runs += sum(
                    run.status not in TERMINAL_STATUSES for run in recent
                )
        provenance = {}
        if self._runs is not None:
            for scan in scans:
                try:
                    run = self._runs.get(scan.run_id)
                except (EntityNotFoundError, KeyError, LookupError):
                    continue
                provenance[scan.run_id] = {
                    "commit_sha": run.source_commit,
                    "image_digest": run.output_values().get("image_digest"),
                }
        return {
            "generated_at": datetime.now(UTC),
            "projects": pipeline_projects,
            "project_ids": pipeline_project_ids,
            "findings": findings,
            "scans": scans,
            "findings_total": len(all_findings),
            "scans_total": len(all_scans),
            "gates_total": len(all_gates),
            "audit_total": len(all_audit),
            "active_runs": active_runs,
            "offset": offset,
            "limit": limit,
            "gate_outcomes": all_gates[offset : offset + limit],
            "audit_events": all_audit[offset : offset + limit],
            "provenance": provenance,
        }

    def snapshot_for_runs(
        self,
        organization_id: UUID,
        project_id: UUID,
        run_ids: tuple[UUID, ...],
    ) -> dict[str, Any]:
        """Return tenant-authorized security evidence for exact release runs."""
        projects, _ = self._projects.list_for_organization(organization_id, 0, 1000)
        projects = tuple(item for item in projects if item.id == project_id)
        pipeline_ids = tuple(
            pipeline.id
            for project in projects
            for pipeline in self._pipelines.list_by_project(project.id, 0, 1000)[0]
        )
        allowed_runs = set(run_ids)
        scans = tuple(
            item
            for item in self._store.list_scans(pipeline_ids)
            if item.run_id in allowed_runs
        )
        authorized_runs = tuple(sorted({item.run_id for item in scans}, key=str))
        findings = self._store.list_findings_for_runs(authorized_runs)
        provenance = {}
        if self._runs is not None:
            for run_id in authorized_runs:
                try:
                    run = self._runs.get(run_id)
                except (EntityNotFoundError, KeyError, LookupError):
                    continue
                provenance[run_id] = {
                    "commit_sha": run.source_commit,
                    "image_digest": run.output_values().get("image_digest"),
                }
        return {
            "generated_at": datetime.now(UTC),
            "scans": scans,
            "scans_total": len(scans),
            "findings": findings,
            "findings_total": len(findings),
            "provenance": provenance,
        }

    def transition(self, organization_id, finding_id, action, actor, **kwargs):
        snapshot = self.snapshot(organization_id)
        return self._store.transition(
            finding_id, tuple(snapshot["projects"]), action, actor, **kwargs
        )
