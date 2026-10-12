import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from app.services.execution.results import CommandExecutionResult

_REPORT_PATHS = {
    "gitleaks": ".sdlc/gitleaks.json",
    "semgrep": ".sdlc/semgrep.json",
    "bandit": ".sdlc/bandit.json",
    "pip_audit": ".sdlc/pip-audit.json",
    "trivy_repository": ".sdlc/trivy-repository.json",
    "trivy_built_image": ".sdlc/trivy-image.json",
}


def apply_security_policy(
    step_definition_id: str,
    result: CommandExecutionResult,
    workspace: Path,
) -> CommandExecutionResult:
    """Convert a valid scanner report into the configured quality-gate outcome."""
    relative_path = _REPORT_PATHS.get(step_definition_id)
    if relative_path is None or result.timed_out or result.exit_code is None:
        return result

    try:
        report = json.loads((workspace / relative_path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return _failed(result)

    if step_definition_id == "semgrep":
        findings = _required_list(report, "results")
        errors = _optional_list(report, "errors")
        if findings is None or errors is None or errors:
            return _failed(result)
        if result.exit_code not in {0, 1} or (result.exit_code == 1 and not findings):
            return result
        return _with_gate(result, _semgrep_fails(findings))

    if step_definition_id == "bandit":
        findings = _required_list(report, "results")
        errors = _optional_list(report, "errors")
        if findings is None or errors is None or errors:
            return _failed(result)
        if result.exit_code not in {0, 1} or (result.exit_code == 1 and not findings):
            return result
        return _with_gate(result, _bandit_fails(findings))

    if step_definition_id in {"trivy_repository", "trivy_built_image"}:
        if result.exit_code != 0:
            return result
        results = _required_list(report, "Results")
        if results is None:
            return _failed(result)
        return _with_gate(result, _trivy_fails(results))

    if step_definition_id == "gitleaks":
        findings = report if isinstance(report, list) else None
        if findings is None:
            return _failed(result)
        if findings:
            return _failed(result)
        return result if result.exit_code != 0 else _passed(result)

    vulnerabilities = _pip_audit_vulnerabilities(report)
    if vulnerabilities is None:
        return _failed(result)
    if result.exit_code == 0:
        return _passed(result)
    if result.exit_code == 1 and vulnerabilities:
        return _passed(result)
    return result


def _required_list(report: Any, key: str) -> list[Any] | None:
    if not isinstance(report, dict):
        return None
    value = report.get(key)
    return value if isinstance(value, list) else None


def _optional_list(report: Any, key: str) -> list[Any] | None:
    if not isinstance(report, dict):
        return None
    value = report.get(key, [])
    return value if isinstance(value, list) else None


def _semgrep_fails(findings: list[Any]) -> bool:
    normalized = {"INFO": "LOW", "WARNING": "MEDIUM", "ERROR": "HIGH"}
    for finding in findings:
        if not isinstance(finding, dict) or not isinstance(finding.get("extra"), dict):
            return True
        severity = str(finding["extra"].get("severity", "")).upper()
        severity = normalized.get(severity, severity)
        if severity not in {"LOW", "MEDIUM", "HIGH", "CRITICAL"}:
            return True
        if severity in {"HIGH", "CRITICAL"}:
            return True
    return False


def _bandit_fails(findings: list[Any]) -> bool:
    for finding in findings:
        if not isinstance(finding, dict):
            return True
        severity = str(finding.get("issue_severity", "")).upper()
        if severity not in {"LOW", "MEDIUM", "HIGH"}:
            return True
        if severity == "HIGH":
            return True
    return False


def _trivy_fails(results: list[Any]) -> bool:
    for target in results:
        if not isinstance(target, dict):
            return True
        vulnerabilities = target.get("Vulnerabilities") or []
        if not isinstance(vulnerabilities, list):
            return True
        for vulnerability in vulnerabilities:
            if not isinstance(vulnerability, dict):
                return True
            severity = str(vulnerability.get("Severity", "UNKNOWN")).upper()
            if severity in {"HIGH", "CRITICAL"}:
                return True
    return False


def _pip_audit_vulnerabilities(report: Any) -> list[Any] | None:
    dependencies = report if isinstance(report, list) else None
    if isinstance(report, dict):
        dependencies = report.get("dependencies")
    if not isinstance(dependencies, list):
        return None
    vulnerabilities: list[Any] = []
    for dependency in dependencies:
        if not isinstance(dependency, dict):
            return None
        items = dependency.get("vulns", dependency.get("vulnerabilities", []))
        if not isinstance(items, list):
            return None
        vulnerabilities.extend(items)
    return vulnerabilities


def _with_gate(
    result: CommandExecutionResult, failed: bool
) -> CommandExecutionResult:
    return _failed(result) if failed else _passed(result)


def _failed(result: CommandExecutionResult) -> CommandExecutionResult:
    return replace(result, exit_code=result.exit_code or 1)


def _passed(result: CommandExecutionResult) -> CommandExecutionResult:
    return replace(result, exit_code=0)
