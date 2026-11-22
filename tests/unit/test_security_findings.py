from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

from fastapi.testclient import TestClient

from app.auth.dependencies import get_authenticated_principal
from app.auth.models import ActorType, AuthenticatedPrincipal
from app.auth.permissions import Role
from app.core.config import settings
from app.core.container import build_development_container
from app.crud.crud_security import InMemorySecurityFindingStore
from app.domain.runs.status import ExecutionStatus
from app.main import create_app
from app.services.security_service import (
    SecurityIngestionService,
    SecurityQueryService,
    compliance_coverage,
    framework_controls,
    normalize_security_report,
)


def test_compliance_mapping_reports_evidence_coverage_not_certification() -> None:
    mappings = framework_controls("Trivy")
    coverage = compliance_coverage({"Trivy"})

    assert mappings["ISO 27001"] == ["A.8.8"]
    assert all(item["coverage_percent"] <= 100 for item in coverage)
    assert all("not certification" in item["statement"] for item in coverage)


def test_semgrep_findings_are_normalized_with_stable_fingerprint() -> None:
    report = {
        "results": [
            {
                "check_id": "python.security.command-injection",
                "path": "app/jobs.py",
                "start": {"line": 42},
                "extra": {"severity": "ERROR", "message": "Unsafe command"},
            }
        ]
    }

    first = normalize_security_report("semgrep", report)
    second = normalize_security_report("semgrep", report)

    assert len(first) == 1
    assert first[0].severity == "HIGH"
    assert first[0].source_location == "app/jobs.py:42"
    assert first[0].fingerprint == second[0].fingerprint


def test_license_and_iac_evidence_are_normalized_without_assuming_compliance():
    licenses = normalize_security_report(
        "license_compliance",
        {
            "dependencies": [
                {
                    "name": "unknown-package",
                    "licenses": [],
                    "decision": "UNKNOWN",
                }
            ]
        },
    )
    iac = normalize_security_report(
        "trivy_iac",
        {
            "Results": [
                {
                    "Target": "main.tf",
                    "Misconfigurations": [
                        {
                            "ID": "AVD-AZU-0001",
                            "Title": "Public access",
                            "Severity": "HIGH",
                        }
                    ],
                }
            ]
        },
    )

    assert licenses[0].severity == "MEDIUM"
    assert licenses[0].rule == "license-unknown"
    assert iac[0].severity == "HIGH"
    assert iac[0].source_location == "main.tf"


def test_duplicate_advisories_in_one_report_are_deduplicated() -> None:
    advisory = {"id": "CVE-2026-1", "description": "duplicate advisory"}
    findings = normalize_security_report(
        "pip_audit",
        {"dependencies": [{"name": "demo", "vulns": [advisory, advisory]}]},
    )

    assert len(findings) == 1


def test_scanner_fields_are_bounded_to_persistence_contract() -> None:
    findings = normalize_security_report(
        "pip_audit",
        {
            "dependencies": [
                {
                    "name": "package",
                    "vulns": [{"id": "CVE-1", "description": "x" * 2000}],
                }
            ]
        },
    )

    assert len(findings[0].title) == 1024
    assert len(findings[0].description) == 2000


def test_gitleaks_normalization_never_persists_matched_secret() -> None:
    findings = normalize_security_report(
        "gitleaks",
        [
            {
                "RuleID": "generic-api-key",
                "File": "settings.py",
                "StartLine": 7,
                "Secret": "must-not-be-persisted",
                "Match": "token=must-not-be-persisted",
            }
        ],
    )

    serialized = repr(findings)
    assert len(findings) == 1
    assert findings[0].severity == "CRITICAL"
    assert "must-not-be-persisted" not in serialized


def test_retained_reports_are_backfilled_with_original_run_provenance(tmp_path) -> None:
    run_id, pipeline_id = uuid4(), uuid4()
    workspace = tmp_path / str(run_id) / ".sdlc"
    workspace.mkdir(parents=True)
    (workspace / "bandit.json").write_text(
        '{"results":[{"test_id":"B602","filename":"job.py",'
        '"line_number":8,"issue_text":"shell","issue_severity":"HIGH"}]}',
        encoding="utf-8",
    )
    started = datetime.now(UTC) - timedelta(seconds=2)
    step = SimpleNamespace(
        step_definition_id="bandit",
        status=ExecutionStatus.FAILED,
        started_at=started,
        finished_at=started + timedelta(seconds=2),
        exit_code=1,
    )
    run = SimpleNamespace(
        id=run_id,
        pipeline_id=pipeline_id,
        stages=(SimpleNamespace(steps=(step,)),),
        config_version=SimpleNamespace(
            id=uuid4(), version=3, content_hash="abc", schema_version=1
        ),
    )
    runs = Mock()
    runs.get.return_value = run
    store = InMemorySecurityFindingStore()
    service = SecurityIngestionService(store)

    first = service.backfill_workspaces(runs, tmp_path)
    second = service.backfill_workspaces(runs, tmp_path)

    assert first == {"imported": 1, "skipped": 0, "invalid": 0}
    assert second == first
    assert store.list_scans((pipeline_id,))[0].run_id == run_id
    findings = store.list_findings((pipeline_id,))
    assert len(findings) == 1
    assert findings[0].rule == "B602"


def test_store_deduplicates_findings_across_runs_and_query_is_project_scoped() -> None:
    store = InMemorySecurityFindingStore()
    pipeline_a, pipeline_b = uuid4(), uuid4()
    finding = normalize_security_report(
        "bandit",
        {
            "results": [
                {
                    "test_id": "B602",
                    "filename": "app/jobs.py",
                    "line_number": 8,
                    "issue_text": "subprocess with shell",
                    "issue_severity": "HIGH",
                }
            ]
        },
    )
    now = datetime.now(UTC)
    run_ids_a = []
    for index in range(2):
        run_id = uuid4()
        run_ids_a.append(run_id)
        store.ingest(
            run_id,
            pipeline_a,
            "Bandit",
            "bandit",
            "FAILED",
            now + timedelta(seconds=index),
            1,
            finding,
        )
    run_id_b = uuid4()
    store.ingest(run_id_b, pipeline_b, "Bandit", "bandit", "FAILED", now, 1, finding)

    organization_id, project_a, project_b = uuid4(), uuid4(), uuid4()
    projects = Mock()
    projects.list_for_organization.return_value = (
        (
            SimpleNamespace(id=project_a, name="Project A"),
            SimpleNamespace(id=project_b, name="Project B"),
        ),
        2,
    )
    pipelines = Mock()
    pipelines.list_by_project.side_effect = lambda project_id, *_args: (
        ((SimpleNamespace(id=pipeline_a),), 1)
        if project_id == project_a
        else ((SimpleNamespace(id=pipeline_b),), 1)
    )
    runs = Mock()
    runs.list.return_value = ((), 0)
    runs.get.return_value = SimpleNamespace(
        source_commit="abc123",
        output_values=lambda: {"image_digest": "repo/app@sha256:" + "a" * 64},
    )

    service = SecurityQueryService(store, projects, pipelines, runs)
    snapshot = service.snapshot(organization_id, project_a)
    runs.reset_mock()
    release_snapshot = service.snapshot_for_runs(
        organization_id, project_a, (run_ids_a[0], run_id_b)
    )

    assert len(snapshot["findings"]) == 1
    assert snapshot["findings"][0].pipeline_id == pipeline_a
    assert snapshot["findings"][0].last_seen_at == now + timedelta(seconds=1)
    assert snapshot["provenance"][snapshot["scans"][0].run_id]["commit_sha"] == "abc123"
    assert snapshot["provenance"][snapshot["scans"][0].run_id]["image_digest"].endswith(
        "a" * 64
    )
    assert snapshot["gate_outcomes"][0].policy_version == 1
    assert {item.run_id for item in release_snapshot["scans"]} == {run_ids_a[0]}
    assert len(release_snapshot["findings"]) == 1
    runs.get.assert_called_once_with(run_ids_a[0])


def test_remediation_workflow_is_persisted_with_complete_audit_history() -> None:
    store = InMemorySecurityFindingStore()
    pipeline_id, run_id = uuid4(), uuid4()
    now = datetime.now(UTC)
    normalized = normalize_security_report(
        "bandit",
        {
            "results": [
                {
                    "test_id": "B602",
                    "filename": "job.py",
                    "line_number": 1,
                    "issue_text": "shell",
                    "issue_severity": "HIGH",
                }
            ]
        },
    )
    store.ingest(run_id, pipeline_id, "Bandit", "bandit", "FAILED", now, 1, normalized)
    finding_id = store.list_findings((pipeline_id,))[0].id

    store.transition(
        finding_id, (pipeline_id,), "assign", "owner", assignee="security@example.com"
    )
    store.transition(finding_id, (pipeline_id,), "acknowledge", "security@example.com")
    store.transition(
        finding_id, (pipeline_id,), "resolve", "security@example.com", reason="fixed"
    )
    reopened = store.transition(finding_id, (pipeline_id,), "reopen", "owner")

    assert reopened.status == "OPEN"
    assert reopened.assigned_to == "security@example.com"
    assert [event.action for event in store.list_audit_events((pipeline_id,))] == [
        "REOPEN",
        "RESOLVE",
        "ACKNOWLEDGE",
        "ASSIGN",
        "DETECTED",
    ]
    store.purge_scan_evidence(now + timedelta(days=1))
    assert store.list_scans((pipeline_id,)) == ()
    assert len(store.list_audit_events((pipeline_id,))) == 5


def test_security_snapshot_is_tenant_scoped(monkeypatch) -> None:
    monkeypatch.setattr(settings, "auth_enabled", False)
    container = build_development_container()
    organization_id, foreign_organization_id = uuid4(), uuid4()
    project = container.projects.create_for_organization(organization_id, "Owned")
    foreign = container.projects.create_for_organization(
        foreign_organization_id, "Foreign"
    )
    principal = AuthenticatedPrincipal(
        subject="security-owner",
        issuer="https://tests.orvion.invalid",
        actor_type=ActorType.USER,
        user_id=uuid4(),
        organization_id=organization_id,
        roles=frozenset({Role.ORGANIZATION_OWNER.value}),
    )
    app = create_app(container)
    app.dependency_overrides[get_authenticated_principal] = lambda: principal

    with TestClient(app) as client:
        response = client.get("/api/v1/security/snapshot")
        paged = client.get("/api/v1/security/snapshot?offset=0&limit=1")
        finding_page = client.get("/api/v1/security/findings?offset=0&limit=1")
        scan_page = client.get("/api/v1/security/scans?offset=0&limit=1")
        gate_page = client.get("/api/v1/security/gates?offset=0&limit=1")
        evidence_page = client.get("/api/v1/security/evidence?offset=0&limit=1")
        audit_page = client.get("/api/v1/security/audit-events?offset=0&limit=1")
        owned = client.get(f"/api/v1/security/snapshot?project_id={project.id}")
        hidden = client.get(f"/api/v1/security/snapshot?project_id={foreign.id}")

    assert response.status_code == 200
    assert response.json()["findings"] == []
    assert paged.status_code == 200
    assert paged.json()["limit"] == 1
    for page_response in (
        finding_page,
        scan_page,
        gate_page,
        evidence_page,
        audit_page,
    ):
        assert page_response.status_code == 200
        assert page_response.json() == {
            "items": [],
            "offset": 0,
            "limit": 1,
            "total": 0,
        }
    assert owned.status_code == 200
    assert hidden.status_code == 404
