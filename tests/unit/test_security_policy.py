import json
from datetime import UTC, datetime

import pytest

from app.services.execution.results import CommandExecutionResult
from app.services.execution.security_policy import apply_security_policy


def _result(exit_code: int = 0) -> CommandExecutionResult:
    now = datetime.now(UTC)
    return CommandExecutionResult("", "", exit_code, now, now)


def _report(tmp_path, relative_path: str, content) -> None:
    path = tmp_path / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(content), encoding="utf-8")


@pytest.mark.parametrize(
    ("severities", "expected_exit_code"),
    [
        (["LOW"], 0),
        (["MEDIUM"], 0),
        (["LOW", "MEDIUM"], 0),
        (["HIGH"], 1),
        (["CRITICAL"], 1),
    ],
)
def test_trivy_gate_preserves_all_findings_and_fails_only_high_or_critical(
    tmp_path, severities, expected_exit_code
) -> None:
    vulnerabilities = [
        {"VulnerabilityID": f"CVE-{index}", "Severity": severity}
        for index, severity in enumerate(severities)
    ]
    report = {"Results": [{"Target": "workspace", "Vulnerabilities": vulnerabilities}]}
    _report(tmp_path, ".sdlc/trivy-repository.json", report)

    result = apply_security_policy("trivy_repository", _result(), tmp_path)

    assert result.exit_code == expected_exit_code
    persisted = json.loads(
        (tmp_path / ".sdlc/trivy-repository.json").read_text(encoding="utf-8")
    )
    persisted_severities = [
        item["Severity"]
        for item in persisted["Results"][0]["Vulnerabilities"]
    ]
    assert persisted_severities == severities


@pytest.mark.parametrize(
    ("severity", "expected_exit_code"),
    [("INFO", 0), ("WARNING", 0), ("ERROR", 1)],
)
def test_semgrep_normalizes_severity(tmp_path, severity, expected_exit_code) -> None:
    _report(
        tmp_path,
        ".sdlc/semgrep.json",
        {"results": [{"check_id": "rule", "extra": {"severity": severity}}]},
    )

    result = apply_security_policy("semgrep", _result(), tmp_path)

    assert result.exit_code == expected_exit_code


def test_semgrep_legacy_finding_exit_is_evaluated_from_valid_report(tmp_path) -> None:
    _report(
        tmp_path,
        ".sdlc/semgrep.json",
        {
            "results": [{"check_id": "rule", "extra": {"severity": "WARNING"}}],
            "errors": [],
        },
    )

    result = apply_security_policy("semgrep", _result(1), tmp_path)

    assert result.exit_code == 0


def test_trivy_image_uses_the_same_high_critical_gate(tmp_path) -> None:
    _report(
        tmp_path,
        ".sdlc/trivy-image.json",
        {
            "Results": [
                {
                    "Target": "image",
                    "Vulnerabilities": [{"Severity": "CRITICAL"}],
                }
            ]
        },
    )

    result = apply_security_policy("trivy_built_image", _result(), tmp_path)

    assert result.exit_code == 1


@pytest.mark.parametrize(
    ("severity", "confidence", "expected_exit_code"),
    [("LOW", "HIGH", 0), ("HIGH", "LOW", 1)],
)
def test_bandit_gates_on_severity_not_confidence(
    tmp_path, severity, confidence, expected_exit_code
) -> None:
    _report(
        tmp_path,
        ".sdlc/bandit.json",
        {"results": [{"issue_severity": severity, "issue_confidence": confidence}]},
    )

    result = apply_security_policy("bandit", _result(), tmp_path)

    assert result.exit_code == expected_exit_code


def test_gitleaks_fails_on_any_finding(tmp_path) -> None:
    _report(tmp_path, ".sdlc/gitleaks.json", [{"RuleID": "generic-api-key"}])

    result = apply_security_policy("gitleaks", _result(1), tmp_path)

    assert result.exit_code == 1


def test_scanner_operational_error_always_fails(tmp_path) -> None:
    _report(tmp_path, ".sdlc/semgrep.json", {"results": []})

    result = apply_security_policy("semgrep", _result(2), tmp_path)

    assert result.exit_code == 2


def test_missing_report_is_an_operational_failure(tmp_path) -> None:
    result = apply_security_policy("trivy_built_image", _result(), tmp_path)

    assert result.exit_code == 1


def test_pip_audit_findings_are_report_only(tmp_path) -> None:
    report = {
        "dependencies": [
            {
                "name": "demo",
                "version": "1.0",
                "vulns": [{"id": "PYSEC-1", "fix_versions": ["1.1"]}],
            }
        ]
    }
    _report(tmp_path, ".sdlc/pip-audit.json", report)

    result = apply_security_policy("pip_audit", _result(1), tmp_path)

    assert result.exit_code == 0
    assert json.loads(
        (tmp_path / ".sdlc/pip-audit.json").read_text(encoding="utf-8")
    ) == report


def test_pip_audit_error_without_findings_still_fails(tmp_path) -> None:
    _report(tmp_path, ".sdlc/pip-audit.json", {"dependencies": []})

    result = apply_security_policy("pip_audit", _result(1), tmp_path)

    assert result.exit_code == 1
